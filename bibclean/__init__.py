"""
bibclean -- the engine behind bibclean.py, usable on its own:

    bibparse   tolerant BibTeX reader/writer that never loses text
    texutil    LaTeX <-> Unicode, comparison keys, name parsing, citekeys
    bibtex_safe  ASCII escapes and brace protection for BibTeX values
    sources    metadata fetchers (dblp, doi.org, Crossref, OpenAlex, S2, arXiv)
    merge      one entry -> proposal with evidence (House, analyze)
    resolve    link / id / title -> stub entry
    dedupe     which entries are the same paper
    texcheck   run real bibtex over entries
    server     the local web UI
    config     ~/.config/bibclean/config.json
"""
__version__ = "0.2"
