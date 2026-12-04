#!/usr/bin/env python3
"""bibclean -- clean, extend and merge .bib files. See README.md, or --help."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from bibclean.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
