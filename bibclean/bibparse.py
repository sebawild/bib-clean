"""
bibparse.py -- a tolerant BibTeX reader that never loses text.

Every byte of the input ends up in exactly one Chunk: either an Entry (with
its original source span) or a Raw chunk (comments, blank lines, @string,
@preamble, @comment, and anything unparseable). Writing the chunks back with
their .raw text reproduces the input byte for byte, so entries the user does
not touch stay exactly as they were.

Field values are kept in their raw BibTeX form ('{...}', '"..."', a number,
a macro name, or a '#' concatenation), plus a convenience .text for the
common single-group case.
"""

import re
from dataclasses import dataclass, field

NAME = re.compile(r"[A-Za-z0-9_:\-\.+/']+")


@dataclass
class Field:
    name: str          # as written (case preserved)
    raw: str           # raw value as written, e.g. '{Foo}' or 'jan' or '"a" # b'

    @property
    def key(self):
        return self.name.lower()

    @property
    def text(self):
        """Inner text for a single braced/quoted value; raw otherwise."""
        r = self.raw.strip()
        if len(r) >= 2 and ((r[0] == "{" and r[-1] == "}" and _balanced_outer(r))
                            or (r[0] == '"' and r[-1] == '"' and "#" not in r[1:-1])):
            return r[1:-1]
        return r

    @property
    def is_macro(self):
        r = self.raw.strip()
        return bool(r) and r[0] not in '{"' and not r.isdigit()


@dataclass
class Entry:
    type: str                      # as written, e.g. 'article', 'ARTICLE'
    key: str
    fields: list = field(default_factory=list)
    raw: str = ""                  # original source text of the whole entry
    start: int = 0
    error: str = ""                # non-empty if parsing was partial

    def get(self, name, default=None):
        for f in self.fields:
            if f.key == name.lower():
                return f
        return default

    def text(self, name, default=""):
        f = self.get(name)
        return f.text if f is not None else default

    def names(self):
        return [f.key for f in self.fields]


@dataclass
class Raw:
    raw: str
    kind: str = "text"             # text | string | preamble | comment | junk
    start: int = 0


def _balanced_outer(s):
    """True if the first '{' of s closes at the last character."""
    depth = 0
    for i, ch in enumerate(s):
        if ch == "\\":
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and i != len(s) - 1:
                return False
    return depth == 0


def _skip_ws(s, i):
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def _read_braced(s, i):
    """s[i] == '{'; return index just past the matching '}'."""
    depth = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced braces")


def _read_quoted(s, i):
    """s[i] == '"'; braces inside protect quotes."""
    depth = 0
    i += 1
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == '"' and depth == 0:
            return i + 1
        i += 1
    raise ValueError("unterminated quoted value")


def _read_value(s, i):
    """Read a possibly '#'-concatenated value starting at s[i]."""
    start = i
    while True:
        i = _skip_ws(s, i)
        if i >= len(s):
            raise ValueError("value runs to end of file")
        ch = s[i]
        if ch == "{":
            i = _read_braced(s, i)
        elif ch == '"':
            i = _read_quoted(s, i)
        else:
            m = NAME.match(s, i)
            if not m:
                raise ValueError(f"unexpected character {ch!r} in value")
            i = m.end()
        j = _skip_ws(s, i)
        if j < len(s) and s[j] == "#":
            i = j + 1
            continue
        return s[start:i].strip(), i


def _parse_entry_body(s, i, close):
    """Parse 'key, name = value, ...' up to the closing delimiter."""
    i = _skip_ws(s, i)
    m = re.compile(r"[^,\s" + re.escape(close) + r"]+").match(s, i)
    if not m:
        raise ValueError("missing citation key")
    key = m.group(0)
    i = _skip_ws(s, m.end())
    fields = []
    while True:
        if i >= len(s):
            raise ValueError("entry runs to end of file")
        if s[i] == close:
            return key, fields, i + 1
        if s[i] == ",":
            i = _skip_ws(s, i + 1)
            continue
        m = NAME.match(s, i)
        if not m:
            raise ValueError(f"expected field name at {s[i:i+20]!r}")
        name = m.group(0)
        i = _skip_ws(s, m.end())
        if i >= len(s) or s[i] != "=":
            raise ValueError(f"expected '=' after field {name!r}")
        raw, i = _read_value(s, i + 1)
        fields.append(Field(name, raw))
        i = _skip_ws(s, i)


def parse(text):
    """-> list of Entry / Raw chunks covering the whole text."""
    chunks = []
    i = 0
    n = len(text)
    pending = 0                      # start of not-yet-emitted raw text
    at = re.compile(r"@\s*([A-Za-z]+)\s*([{(])")
    while True:
        m = at.search(text, i)
        if not m:
            break
        typ, opener = m.group(1), m.group(2)
        close = "}" if opener == "{" else ")"
        kind = typ.lower()
        try:
            if kind in ("comment", "preamble", "string"):
                if opener == "{":
                    end = _read_braced(text, m.end() - 1)
                else:
                    end = text.index(")", m.end()) + 1
                if m.start() > pending:
                    chunks.append(Raw(text[pending:m.start()], "text", pending))
                chunks.append(Raw(text[m.start():end], kind, m.start()))
                i = pending = end
                continue
            key, fields, end = _parse_entry_body(text, m.end(), close)
            if m.start() > pending:
                chunks.append(Raw(text[pending:m.start()], "text", pending))
            chunks.append(Entry(typ, key, fields, text[m.start():end], m.start()))
            i = pending = end
        except ValueError as e:
            # Unparseable: keep it as junk up to the next line starting with '@'
            nxt = re.compile(r"^\s*@", re.M).search(text, m.end())
            end = nxt.start() if nxt else n
            if m.start() > pending:
                chunks.append(Raw(text[pending:m.start()], "text", pending))
            chunks.append(Raw(text[m.start():end], "junk", m.start()))
            chunks[-1].error = str(e)
            i = pending = end
    if pending < n:
        chunks.append(Raw(text[pending:], "text", pending))
    return chunks


def strings(chunks):
    """@string macros -> {name_lower: inner text}."""
    out = {}
    for c in chunks:
        if isinstance(c, Raw) and c.kind == "string":
            m = re.match(r"@\s*string\s*[{(]\s*([^=\s]+)\s*=\s*(.*)[})]\s*$", c.raw, re.S | re.I)
            if m:
                v = Field("x", m.group(2).strip())
                out[m.group(1).lower()] = v.text
    return out


# ------------------------------------------------------------------ writing

ORDER = ["title", "author", "editor", "booktitle", "journal", "series",
         "volume", "number", "pages", "chapter", "edition", "publisher",
         "organization", "institution", "school", "address", "howpublished",
         "type", "year", "note", "doi", "eprint", "url"]


def format_entry(typ, key, fields, indent="\t"):
    """fields: list of (name, raw_value). Raw values are written as given."""
    body = ",\n".join(f"{indent}{name} = {raw}" for name, raw in fields)
    return f"@{typ}{{{key},\n{body}\n}}"


def brace(text):
    """Wrap inner text as a BibTeX value."""
    return "{" + text + "}"


def roundtrip_ok(text):
    return "".join(c.raw for c in parse(text)) == text
