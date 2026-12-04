# DEVNOTES — bibclean

Local tool that cleans, extends and merges `.bib` files for `alphaurl`, entry
by entry, with a diff UI. Standard-library Python plus one HTML page. User
documentation: `README.md`.

History: the engine and the review UI were written in October 2026 as part
of a larger private tool chain; its own repository since 4 Dec 2026.

Last checked: 4 Dec 2026 (section 7).

---

## 1. Layout and who uses what

    bibclean.py            launcher
    bibclean/              the package
      cli.py   server.py   ui.html          the standalone tool
      resolve.py   dedupe.py                new on 4 Dec 2026
      merge.py   sources.py   texcheck.py   the engine
      bibparse.py   texutil.py   bibtex_safe.py
      config.py   housestyle.json
    tests/

The package is also imported by other tools: `merge` (House, `bib_text`,
`bib_title`, `bib_pages`, `analyze`), `bibparse`, `texutil`, `bibtex_safe`,
`texcheck`, `sources` and, for a review UI over generated entries, `server`.
That is the interface to keep stable:

- `merge.House(path, hide_urls=())`, `merge.analyze(entry, house, choice=None, idx=None, fill=False)`
- `server.load(text, name, path, out=None)`, `server.SAVE_HOOK`, `server.HOUSE`,
  `server.SESSION["save_label"]`, `server.SESSION["embedded"]`, `server.serve_forever(port, browser)`
- `sources.MAILTO`, `sources.REFRESH`

Nothing personal is hard-wired: the contact address (`mailto`) and hiding
links to one's own pages (`hide_urls`) are settings; a tool that embeds the
package can pass its own patterns to `House` and its own `housestyle.json`.

## 2. The collection (server.py)

The server holds the chunks of all files in order (`SESSION["chunks"]`), the
entries among them, and per entry where it came from, whether it is a stub,
and its duplicate signature. Entry indices never change during a session:
joining and adding only append. The browser holds all decisions; a reload of
the page loses them (the lookups are cached, the decisions are not).

- `load` starts a collection; `join` appends a file; `add` appends stubs
  (`NEW1`, `NEW2`, ...) or pasted entries.
- `export` builds the file from the decisions. In file order, every chunk
  that is not a dropped entry is written back verbatim; blank lines left by
  a dropped entry are swallowed. A decision `{"mode": "drop", "into": k}`
  means "merged into entry k" and adds a rename to the sed script.
  A stub with no decision is never written.
- `save` writes to `SESSION["out"]` (the opened file unless `-o`). If that
  is the opened file: refuse if the file changed on disk since it was read,
  copy the pre-run state to `<cache>/backups/` once per run, and then reload
  the saved text as the new collection.
- Embedded use: `SAVE_HOOK` replaces `save`; the UI hides
  Add / Join / Open.

## 3. Sources and weights

| Source | Weight | Notes |
|---|---|---|
| dblp | 3 | **Via SPARQL** (`sparql.dblp.org`). The search API and `.bib` export are behind an Anubis bot wall since autumn 2026, also from a university network. Full-text title search via QLever `ql:contains-word`; DOIs are stored upper-case. |
| Crossref / DataCite | 2 | doi.org CSL-JSON. The raw doi.org BibTeX is shown as "what doi2bib shows" (doi2bib is a proxy for exactly that request; in testing it truncated one response). |
| arXiv | 1.5 | API, 3 s between requests (their terms). |
| your file | 1 | |
| OpenAlex | 1 | uses online-first year, often one year early |
| Semantic Scholar | 0.5 | venues can be wrong ("Embedded Systems and Applications" for ESA); rate-limits shared addresses heavily |

Registrar quirks seen: SIAM files *Ismaili Alaoui* as given "Ziad Ismaili", family
"Alaoui"; Crossref truncates subtitles ("The webgraph framework I"); Crossref titles carry
MathJax (`\(\mbox{O}(m)\)`, converted to `$O(m)$`); DataCite writes LIPIcs DOIs in lower case.

Without `mailto`, Crossref answered the first request of a run with 429
several times in testing (the retry got through).

## 4. Decision rules (merge.py)

**Voting.** Per logical field (type, author, title, venue, year, series, volume, number,
pages, publisher, doi, eprint) values are grouped by a normalized key; a group's score is
the sum of its sources' weights.
- File value in the winning group → kept; only house-style changes (kind `style`).
- File value outvoted → replaced only if winner ≥ 2 × file group **and** ≥ 60% of all
  weight (`changed`); else kept (`disputed`).
- Field missing → added only with weight ≥ 2 behind it (`added`); else shown as
  `available`, takeable with one key.

**Grouping keys.** Authors: (last word of surname, first initial) per author, in order.
Titles: lower-case alphanumerics; apostrophes, `&`/and, math markup ignored; groups merge
at ≥ 0.96 similarity. Venues: resolved to a dblp stream id where possible. Pages: dash-insensitive.

**Versions.**
- DOI in file → that is the paper.
- No DOI → dblp + Crossref title search (title ≥ 0.85/0.9 similar, author overlap ≥ 50%;
  near-exact title + same year overrides a mangled author list). One clear published match
  → DOI added; several → question.
- arXiv-only entry → upgraded to the published version **only via a formal link**:
  DataCite `IsVersionOf`, Crossref `has-preprint`/`is-preprint-of`, or the arXiv record
  listing the DOI. Informal evidence (dblp same-title record, Semantic Scholar) → question.
  The arXiv id stays as `eprint`.
- `eprint` on a published entry: added automatically only with formal evidence. Informal
  evidence only, several formal candidates, or a formal link contradicting the file's
  eprint → question (default: no change).
- Answers accumulate per entry (choice dicts are merged), so answering the eprint question
  keeps an earlier version answer.

**House rules.** `url`→`urlHidden` when a DOI exists, the URL is a DOI link, the arXiv page
of the eprint, or matches `hide_urls`. `month`→`monthHidden`. Junk fields removed (ISSN,
keywords, abstract, archivePrefix, primaryClass, BibDesk fields, …). Misspelled names renamed
(`volumne`, `editors`, `authors`). `@online`→`@misc`, `@thesis`→`@phdthesis`/`@mastersthesis`
(from `type`), `institution`→`school` for theses. Page ranges with `--`. Non-ASCII → LaTeX
escapes. Titles brace-protected by `bibtex_safe.protect` (only if the title has no braces).
Field names lower-cased silently.

**Underscores** (4 Dec 2026). `texutil.unescape_underscores` turns `\_`,
`{\_}`, `\textunderscore` into `_`; `norm_doi`, `sources.doi_of_url` and
`resolve.clean_doi` apply it, so lookups, duplicate signatures and the Add
dialog see the real DOI. Before, an escaped DOI went to doi.org as is and
every source came back empty, silently.

How they are *written* is a setting of the collection, because no spelling
suits every style (compiled with alphaurl + hyperref: with `\_` the link is
right but `\path` prints the backslash; plain `_` is right in both; a style
printing the DOI as bare text needs `\_`). `server._settle_underscores`:
the user's switch from the sidecar (`underscores`), else the file's own
consistent spelling, else config `underscores` (source `mixed` / `default`).
`merge.underscore_mode(rows, mode)` re-spells the `doi` / `url` / `urlHidden`
rows at the end of `analyze` and marks a re-spelled file value as *style*
(`UNDERSCORE_WHY[mode]`); `usRows` in the UI is the same function, so the
header switch works without new lookups. At export,
`server._apply_underscores` re-spells those fields in *every* written entry
by substitution inside the field (the rest of the text stays byte for byte),
which is what "a setting of the file" means. Reviewed entries whose text
only changed that way stay reviewed (`_remember_saved`). `bibclean.py add
--to` follows the target file's majority spelling.

**Citekeys.** All surnames (von part included) in CamelCase + year; ä→ae etc., other
diacritics stripped. Collisions get a/b/c in file order. The UI shows renames; export
writes a sed script for `\cite…{…}` (ambiguous old keys are left alone).

## 5. Adding papers (resolve.py, `fill` mode)

A link is only used to *identify* the paper: `resolve.stub()` returns a stub
entry holding a DOI, an arXiv id, or title/authors/year read from a page.
`merge.analyze(..., fill=True)` then builds the entry from the usual sources.
Differences to cleaning an existing entry:

- There is no file value to protect. Fields are taken from the sources
  whatever their weight; the stub's own value is only the fallback when no
  source has one (e.g. a page's title when nothing was found). The stub does
  not vote on the entry type.
- Exceptions: the stub's `eprint` is kept as given (it is what the user asked
  for), and a DOI typed in mixed case is kept in that spelling (registrars
  disagree on case; DataCite's lower case is the worst).
- A title search that finds exactly one published match with title similarity
  ≥ 0.95 is accepted without the second confirmation an existing entry needs.
- The version rules are unchanged: an arXiv id is upgraded only via a formal
  link; a title with several published versions becomes a question.

Order of recognition for one line: Semantic Scholar URL → dblp record URL →
arXiv URL or bare id → DOI anywhere in the string (checked against doi.org or
dblp) → any other URL (`citation_doi`, `citation_arxiv_id`, else
`citation_title` / `citation_author` / date) → a title (≥ 2 words).
Publisher pages are fetched with a browser User-Agent, not cached, and with
`curl_cffi` when it is installed.

`bibclean.py add` (no UI) does the same per link, never asks, skips papers
the target file already has (`dedupe`), and gives a colliding key the next
free letter (`Wild2018b`), since it cannot rename the existing entry.

## 6. Duplicates (dedupe.py, UI)

`signature(entry)`: DOI, arXiv id, normalized title, first author's surname,
year, preprint flag, from the entry's own fields. The UI refines them with
what the lookups found (target DOI, proposed eprint, proposed title) and asks
`/api/dups` again after every lookup and decision. Links:

| Kind | When | Bulk merge (`M`) |
|---|---|---|
| `id` | same DOI; or same arXiv id without conflicting DOIs | yes |
| `version` | one side is a preprint or has no DOI, the other is published | no |
| `title` | same title and first author; or two different DOIs | no |

Groups are the connected components. Title matching is exact on the
normalized title (≥ 12 characters), so typos in titles are only caught once
the lookup has put the same DOI on both.

Merging is done in the browser: the others get `decision: drop` and
`mergedInto: k`; `applyMerges(k)` rebuilds from scratch what entry k takes
over (so undoing and re-lookups are safe): a field is taken only if k has no
value in that slot (`url`/`urlHidden` and `month`/`monthHidden` are one slot)
and no rule removed it; a `url` taken over is hidden if k has a DOI. An entry
that others were merged into is exported as shown even if not accepted yet.
Exact copies (same text up to whitespace) are dropped on load, as before.

Decided 4 Dec 2026: nothing but exact copies is merged or removed without a
key press, because citing two versions of a paper can be deliberate.

## 6a. Versions: conference paper / full paper (versions.py, UI)

Requirement (4 Dec 2026): citations should go to the conference paper *and*
the full paper, so the file records which entries are versions of one paper,
"where clear or manually confirmed".

What the sources give (checked 4 Dec 2026 on six known pairs):
- Crossref `relation` was empty for all of them, in both directions; DataCite
  relates LIPIcs papers to their arXiv version only. So there is no formal
  conference↔journal link to read.
- The journal version's landing page often has the footnote in its HTML
  (Springer: yes). ACM, SIAM, Elsevier: blocked or script-only from the test
  machine. Dagstuhl pages have a "Related Versions" block (mostly arXiv).
- arXiv comments often say it in free text.
- dblp answers "other records sharing authors with this one" in one SPARQL
  query (`sources.dblp_coauthored`, about 0.5 s). Venues missing from dblp and
  Crossref (AofA 2014) cannot be found at all.

`versions.find()` therefore: candidates from dblp (shared authors) and
Crossref (title search), scored by `title_score` (sequence ratio, or 0.9 ×
containment of the shorter title's words); sentences about another version
from the page and the arXiv comment (`MARKER`, and they must speak about
"this paper", which keeps reference lists out); a sentence *fits* a candidate
by venue (house style table, stream acronym, or stream title) and year. A DOI
inside such a text is taken directly. For a conference entry the note is on
the journal side, so the pages of the best three journal candidates are read.
Evidence `stated` > `same` > `similar`; thresholds: `same` needs title ≥ 0.9
and equal or nested author sets; `similar` needs title ≥ 0.7 and two shared
authors, and a different kind of venue. Pages are cached for 30 days in
`~/.cache/bibclean/pages/`.

Only `stated` counts as clear: such a candidate is linked without asking if
it is already in the collection. Nothing is ever added to the collection
without a click.

Links live in the browser as `{a, b, ra, rb}` (entry indices and roles) and
become fields at export, with the keys the file will really have (an entry
kept as original keeps its old key). For entries kept as original the server
appends the field to the entry's own text (`server._with_fields`), so the
rest stays byte for byte. Link fields whose key resolves to an entry are
taken out of the field table and managed as links; unresolved ones stay
ordinary fields. A linked pair is not flagged as duplicate. Links follow
merges; a link to a removed entry is not written.

Not done: `preprint` links are only read, written and made by hand (`l` on a
preprint/published pair); the search does not propose preprints, since an
arXiv version normally lives in `eprint`. Nothing changes what a style
prints: citing both versions still means `\cite{conf,journal}` in the text.

## 6b. Memory: `<name>.bibclean.json` (server.py, UI)

Decided 4 Dec 2026: a sidecar file next to the `.bib`, not a marker field in
the entries (clutter, and it could not hold a review in progress).

    reviewed  {fingerprint: {key, date, verdict, seen?, checked?}}
    not_dup   [[fingerprint, fingerprint]]
    session   {source, saved, extras, n_new, state} or null

- Fingerprint: SHA-1 of the entry's text with whitespace collapsed, 16 hex
  digits. Any other change to an entry makes it "not reviewed" again; that is
  the intended way to get a hand-edited entry re-checked.
- `reviewed` is written at Save into the sidecar of the file that is written:
  one record per entry with an explicit decision (accepted, kept, or an
  earlier review carried over), keyed by the fingerprint of the text as
  written. On open, such entries get `decision: original` and are not queued
  for lookup (`--recheck`, key `c`: they are).
- `seen` is the fingerprint of the proposal the user saw. It is only known
  when the entry was kept unchanged (the proposal then refers to exactly this
  text); for accepted entries the first re-check establishes it: quiet if the
  engine has nothing to change (status `same`), flagged otherwise.
- `session`: the browser posts its state 1.2 s after any change
  (`/api/state`): per entry the decision, answers, key override and the rows
  that differ from the proposal; links; different-paper pairs. The server
  adds what it holds itself: the text of joined files and the stubs of added
  papers, in order (`extras`), so entry numbers are the same after a
  restart. It is valid while the fingerprint of the opened file's text
  (`source`) matches; otherwise it is dropped with a note. Saving in place
  clears it (the review went into the file).
- Not remembered: version search results, and anything for pasted or
  dropped files (no path to put the file next to). In embedded mode
  (`SAVE_HOOK`) there is no memory.
- An entry edited but not accepted is written as original; the edit stays
  in the review (carried over the save). The Export dialog counts these.

## 6c. Saving, keys, and the view (4 Dec 2026, later)

The tool's normal case is an existing project: a `.bib` that `.tex` files
cite. Three decisions follow from that.

- **Save in place, often.** The target is always the opened file (`-o`
  aside); `--copy`, `in_place` and `refs.clean.bib` were removed the same
  evening, since the user's bib files are all under git and git is the undo.
  The pre-run state is copied once per process and path (`BACKED_UP`) to
  `<cache>/backups/<stem>-<hash of path>/`, last 20 kept, so nothing lands
  in the user's repository. `s` / Ctrl+S exports with "undecided entries
  stay as they are" and saves without a dialog; BibTeX errors in the result
  block the save and open the dialog. Missing `bibtex` / `.bst` is not an
  error (`texcheck.run` returns `available: False`): the save goes through
  and says it was not checked.
- **Continuity across a save.** After an in-place save the server reloads
  the saved text as the collection (entry numbers change when entries were
  removed) and returns `map` (old number → new, matched by fingerprint of
  the written text). The browser carries over, for every entry that was
  undecided, its lookup result (`ST.preres`, no second request) and its
  edits, answers and rename flag (`entryBlob`), and stays on the same entry.
  Accepted and kept entries come back as reviewed.
- **Citekeys are never renamed implicitly.** `keepsKey()`: an existing entry
  keeps its key unless `st.rename` was set by the Keys dialog or the entry's
  Rename button; added papers get the pattern's key. A rename stands on its
  own: an entry not accepted is written as original with the new key
  (decision field `rekey`, applied by `server.export`). A key difference no
  longer makes an entry "style" (which also ends the perpetual "style" of
  suffixed keys). Merging still removes keys; that is announced like a
  rename. After a save that changed keys a banner names them and the sed
  command; `renames.sed` is appended to, never overwritten, because earlier
  renames may not have been applied yet. Embedding tools that freeze keys
  themselves are unaffected.
- **View.** Column order is "now" (plain) then "your file, with what
  changes" (word diff), the convention of a diff against the repository
  state. The same order in the BibTeX-rendered preview. Row buttons and the
  entry toolbar call the same functions as the keys.

## 7. Test record

4 Dec 2026:
- `tests/test_offline.py`: 51 checks pass (parser, normalization, stubs,
  duplicate kinds, join, export with merges, save in place and next to the
  file, version notes and link fields, memory).
- Memory, browser: decide / edit / link / add, then reload and restart (all
  restored, added paper included); save in place (reviewed entries ✓✓ and not
  looked up; session cleared); `--recheck` (reviewed entries quiet).
- Versions, engine: STOC 2020 ↔ SICOMP 2022 (`same`, both directions; pages
  blocked), ESA 2020 ↔ Algorithmica 2021 (`stated`, both directions, from the
  Springer footnote), ESA 2012 ↔ TALG 2015 (`similar`: retitled, one more
  author), Algorithmica 2016 ↔ AofA 2014 (note found, no record: reported).
  Browser: `l` on a flagged pair, `v`, "Add it and link", `V`, export with a
  mix of accepted and original entries, reopen (links read back, renamed
  keys followed).
- Embedding: a tool that generates entries from its own data produced
  byte-identical output before and after the move to the package (51
  entries); embedded mode and the write-back hook run.
- Browser (Playwright, Chrome, 1440 px): a 7-entry collection from two files
  with an exact copy, a no-DOI / DOI / arXiv triple and a cross-file pair:
  groups found after lookup, `m`, `M`, undo, Add dialog (DOI, arXiv id, ACM
  link, title with two published versions → question → answer, nonsense
  title → "Not found"), Export, Save to a new file and reload. BibTeX check
  of the results: 0 errors, 0 warnings. No console errors.
- `bibclean.py add`: DOI, arXiv id (formal upgrade), ACM / SIAM / LIPIcs
  links, dblp record link, titles; `--to` with duplicate skip.
- Not tested: Semantic Scholar links (rate-limited from the test machine),
  `curl_cffi`, publisher pages that need it, more than one browser tab on
  one server.

17 Oct 2026 (engine):
- A real 155-entry bibliography: all entries through the engine, no crashes. Found among others:
  Algorithmica year 2020 vs 2021; `Garey Michael, R` (Google Scholar mangling);
  `and others` on a 3-author paper; abbreviated first names; two formal arXiv upgrades;
  Crossref-only DOIs for physics/biology papers; 35 repeated keys (exact copies removed).
- The parser round-trips two real files byte for byte.

## 8. Known gaps

- A review is remembered per file path; pasted or dropped files are not.
- Per-field memory does not exist: the unit is the entry (see 6b).
- Short or generic titles are often not found by the title search (dblp's
  full-text search needs words of ≥ 3 letters; "Lazy B-Trees" fails).
- Title matching for duplicates is exact after normalization; no fuzzy match.
- No static (browser-only) mode; dblp SPARQL and doi.org allow CORS, arXiv
  does not (checked 4 Dec 2026). A hosted version was considered and dropped.
- `booktitle` from `housestyle.json` includes the year, so alphaurl prints it twice
  (open; change `format.booktitle` to `"{name}"` to drop it).
- Crossref's `volume` for proceedings (e.g. "51" for STOC 2020) is added like
  any other field with weight 2.
- The sed script assumes keys appear inside `\cite…{}`; `\nocite`, biblatex
  `\textcite` are covered, custom macros are not.
- Not tested at narrow (phone) width beyond the CSS breakpoint.
- Publisher pages without `citation_*` tags in their HTML (seen: OpenReview forum
  pages) cannot be read; use the DOI or the title.

## 9. Earlier changes worth knowing

- `texcheck.find_bst` returns an absolute path (kpsewhich answers `./alphaurl.bst`
  when the file sits in the working directory, and bibtex then failed silently).
- `House.canon_publisher` takes the longest matching prefix ("Springer Vieweg
  Wiesbaden" is Springer Vieweg, not Springer).
- `bibtex_safe.protect` judges hyphenated words part by part: `{B}-Trees`,
  `{RNA}-{RNA}`, `{Euler}-Tour`, but Dual-Pivot / Nearly-Optimal unbraced; it braces
  words outside math instead of refusing titles that contain `$`.
- `bibtex_safe.ascii()` skips `$…$` spans and no longer escapes an already-escaped
  special; `specials=False` for values that are LaTeX already.
- If the port is taken (typically by a session still running in another
  terminal), the next free one is used and named.
