"""Light classifier for the DDL and DML that matter for migration safety.

This is not a PostgreSQL grammar. It recognizes the statement shapes the
rules need and records everything else as kind="other".
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .lexer import PUNCT, QIDENT, STRING, WORD, Token
from .splitter import Statement


@dataclass
class Action:
    kind: str
    column: str | None = None
    name: str | None = None
    detail: dict = field(default_factory=dict)


@dataclass
class Parsed:
    kind: str
    table: str | None = None
    index_name: str | None = None
    concurrently: bool = False
    actions: list[Action] = field(default_factory=list)
    has_where: bool = False
    lock_mode: str | None = None
    setting: str | None = None
    value: str | None = None
    is_local: bool = False
    tables: list[str] = field(default_factory=list)
    full: bool = False
    target: str | None = None


def ident(tok: Token) -> str:
    if tok.kind == QIDENT:
        body = tok.text[1:-1] if not tok.text.upper().startswith("U&") else tok.text[3:-1]
        return body.replace('""', '"')
    return tok.text.lower()


class Cursor:
    def __init__(self, toks: list[Token]) -> None:
        self.t = toks
        self.i = 0

    def peek(self, k: int = 0) -> Token | None:
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def up(self, k: int = 0) -> str:
        tok = self.peek(k)
        return tok.upper if tok else ""

    def accept(self, *words: str) -> bool:
        if all(self.up(k) == w for k, w in enumerate(words)):
            self.i += len(words)
            return True
        return False

    def done(self) -> bool:
        return self.i >= len(self.t)

    def name(self) -> str | None:
        """Read a possibly qualified name."""
        tok = self.peek()
        if tok is None or tok.kind not in (WORD, QIDENT):
            return None
        parts = [ident(tok)]
        self.i += 1
        while self.peek() is not None and self.peek().text == "." and self.peek(1) is not None and self.peek(1).kind in (WORD, QIDENT):
            parts.append(ident(self.peek(1)))
            self.i += 2
        return ".".join(parts)

    def rest(self) -> list[Token]:
        out = self.t[self.i :]
        self.i = len(self.t)
        return out


def text_of(toks: list[Token]) -> str:
    """Rebuild source text from tokens: one space where the source had a gap (or a comment)."""
    out: list[str] = []
    prev = None
    for t in toks:
        if prev is not None and t.start != prev.end:
            out.append(" ")
        out.append(t.text)
        prev = t
    return "".join(out)


def split_top_level(toks: list[Token], sep: str = ",") -> list[list[Token]]:
    parts: list[list[Token]] = [[]]
    depth = 0
    for t in toks:
        if t.kind == PUNCT and t.text in "([":
            depth += 1
        elif t.kind == PUNCT and t.text in ")]":
            depth -= 1
        if depth == 0 and t.kind == PUNCT and t.text == sep:
            parts.append([])
            continue
        parts[-1].append(t)
    return [p for p in parts if p]


def _paren_group(toks: list[Token], start: int) -> tuple[list[Token], int]:
    """toks[start] is '('; return inner tokens and index after the matching ')'."""
    depth = 0
    for j in range(start, len(toks)):
        if toks[j].kind == PUNCT and toks[j].text == "(":
            depth += 1
        elif toks[j].kind == PUNCT and toks[j].text == ")":
            depth -= 1
            if depth == 0:
                return toks[start + 1 : j], j + 1
    return toks[start + 1 :], len(toks)


_COLUMN_CONSTRAINT_WORDS = {"NOT", "NULL", "CONSTRAINT", "CHECK", "UNIQUE", "PRIMARY", "REFERENCES", "GENERATED", "COLLATE", "DEFAULT"}


def _column_def(toks: list[Token]) -> dict:
    """Parse `name type [constraints...]` from ADD COLUMN or CREATE TABLE."""
    info: dict = {"type": "", "default": None, "default_tokens": [], "not_null": False, "generated_stored": False, "identity": False, "references": None, "check": None}
    if not toks:
        return info
    i = 1
    type_toks: list[Token] = []
    depth = 0
    while i < len(toks):
        t = toks[i]
        if depth == 0 and t.upper in _COLUMN_CONSTRAINT_WORDS:
            break
        if t.kind == PUNCT and t.text == "(":
            depth += 1
        elif t.kind == PUNCT and t.text == ")":
            depth -= 1
        type_toks.append(t)
        i += 1
    info["type"] = text_of(type_toks).lower().replace(" ( ", "(").replace(" )", ")")
    while i < len(toks):
        u = toks[i].upper
        if u == "DEFAULT":
            j = i + 1
            depth = 0
            expr: list[Token] = []
            while j < len(toks):
                t = toks[j]
                if depth == 0 and t.upper in _COLUMN_CONSTRAINT_WORDS - {"NULL"}:
                    break
                if depth == 0 and t.upper == "NULL" and expr:
                    break
                if t.kind == PUNCT and t.text == "(":
                    depth += 1
                elif t.kind == PUNCT and t.text == ")":
                    depth -= 1
                expr.append(t)
                j += 1
            info["default"] = text_of(expr)
            info["default_tokens"] = expr
            i = j
            continue
        if u == "NOT" and i + 1 < len(toks) and toks[i + 1].upper == "NULL":
            info["not_null"] = True
            i += 2
            continue
        if u == "GENERATED":
            seg = [t.upper for t in toks[i : i + 8]]
            if "IDENTITY" in seg:
                info["identity"] = True
            j = i + 1
            while j < len(toks) and not (toks[j].kind == PUNCT and toks[j].text == "("):
                j += 1
            if j < len(toks):
                _, after = _paren_group(toks, j)
                if after < len(toks) and toks[after].upper == "STORED":
                    info["generated_stored"] = True
                elif "IDENTITY" not in seg and (after >= len(toks) or toks[after].upper != "VIRTUAL"):
                    # PostgreSQL 18 defaults to VIRTUAL; 17 and older require STORED.
                    info["generated_stored"] = False
                i = after
                continue
        if u == "REFERENCES":
            c = Cursor(toks[i + 1 :])
            info["references"] = c.name()
        if u == "CHECK" and i + 1 < len(toks) and toks[i + 1].text == "(":
            inner, _ = _paren_group(toks, i + 1)
            info["check"] = text_of(inner)
        i += 1
    return info


def _table_constraint(c: Cursor, name: str | None) -> Action:
    toks = c.rest()
    words = [t.upper for t in toks]
    ctype = "OTHER"
    if words[:2] == ["FOREIGN", "KEY"]:
        ctype = "FOREIGN KEY"
    elif words[:1] == ["CHECK"]:
        ctype = "CHECK"
    elif words[:1] == ["UNIQUE"]:
        ctype = "UNIQUE"
    elif words[:2] == ["PRIMARY", "KEY"]:
        ctype = "PRIMARY KEY"
    elif words[:1] == ["EXCLUDE"]:
        ctype = "EXCLUDE"
    elif words[:2] == ["NOT", "NULL"]:
        ctype = "NOT NULL"
    detail: dict = {"type": ctype, "not_valid": False, "using_index": False, "check": None, "columns": [], "ref_table": None}
    if len(words) >= 2 and words[-2:] == ["NOT", "VALID"]:
        detail["not_valid"] = True
    if "USING" in words and "INDEX" in words and words.index("INDEX") == words.index("USING") + 1:
        detail["using_index"] = True
    if ctype == "CHECK" and len(toks) > 1 and toks[1].text == "(":
        inner, _ = _paren_group(toks, 1)
        detail["check"] = text_of(inner)
        detail["check_tokens"] = inner
    for j, t in enumerate(toks):
        if t.text == "(" and ctype in ("FOREIGN KEY", "UNIQUE", "PRIMARY KEY"):
            inner, _ = _paren_group(toks, j)
            detail["columns"] = [ident(x) for x in inner if x.kind in (WORD, QIDENT)]
            break
    if "REFERENCES" in words:
        rc = Cursor(toks[words.index("REFERENCES") + 1 :])
        detail["ref_table"] = rc.name()
    return Action("add_constraint", name=name, detail=detail)


def _alter_action(toks: list[Token]) -> Action:
    c = Cursor(toks)
    if c.accept("ADD"):
        if c.accept("CONSTRAINT"):
            name = c.name()
            return _table_constraint(c, name)
        if c.up() in ("FOREIGN", "CHECK", "UNIQUE", "PRIMARY", "EXCLUDE"):
            return _table_constraint(c, None)
        c.accept("COLUMN")
        c.accept("IF", "NOT", "EXISTS")
        rest = c.rest()
        if not rest:
            return Action("other", detail={"text": text_of(toks)})
        return Action("add_column", column=ident(rest[0]), detail=_column_def(rest))
    if c.accept("ALTER"):
        c.accept("COLUMN")
        col_tok = c.peek()
        col = ident(col_tok) if col_tok else None
        c.i += 1
        if c.accept("TYPE") or c.accept("SET", "DATA", "TYPE"):
            rest = c.rest()
            words = [t.upper for t in rest]
            using = None
            type_toks = rest
            if "USING" in words:
                k = words.index("USING")
                type_toks, using = rest[:k], text_of(rest[k + 1 :])
            return Action("alter_type", column=col, detail={"type": text_of(type_toks).lower(), "using": using})
        if c.accept("SET", "NOT", "NULL"):
            return Action("set_not_null", column=col)
        if c.accept("DROP", "NOT", "NULL"):
            return Action("drop_not_null", column=col)
        if c.accept("SET", "DEFAULT"):
            rest = c.rest()
            return Action("set_default", column=col, detail={"default": text_of(rest), "default_tokens": rest})
        if c.accept("DROP", "DEFAULT"):
            return Action("drop_default", column=col)
        return Action("alter_column_other", column=col, detail={"text": text_of(toks)})
    if c.accept("VALIDATE", "CONSTRAINT"):
        return Action("validate_constraint", name=c.name())
    if c.accept("DROP"):
        if c.accept("CONSTRAINT"):
            c.accept("IF", "EXISTS")
            return Action("drop_constraint", name=c.name())
        c.accept("COLUMN")
        c.accept("IF", "EXISTS")
        tok = c.peek()
        return Action("drop_column", column=ident(tok) if tok else None)
    if c.accept("RENAME"):
        if c.accept("TO"):
            return Action("rename_table", name=c.name())
        if c.accept("CONSTRAINT"):
            old = c.name()
            c.accept("TO")
            return Action("rename_constraint", name=old, detail={"new": c.name()})
        c.accept("COLUMN")
        old = c.name()
        c.accept("TO")
        return Action("rename_column", column=old, detail={"new": c.name()})
    if c.accept("SET", "SCHEMA"):
        return Action("set_schema", name=c.name())
    return Action("other", detail={"text": text_of(toks)})


def _parse_alter_table(c: Cursor) -> Parsed:
    c.accept("IF", "EXISTS")
    c.accept("ONLY")
    table = c.name()
    if c.peek() is not None and c.peek().text == "*":
        c.i += 1
    rest = c.rest()
    actions = [_alter_action(part) for part in split_top_level(rest)]
    return Parsed("alter_table", table=table, actions=actions)


def _parse_create_index(c: Cursor, unique: bool) -> Parsed:
    conc = c.accept("CONCURRENTLY")
    c.accept("IF", "NOT", "EXISTS")
    name = None
    if c.up() != "ON":
        name = c.name()
    c.accept("ON")
    c.accept("ONLY")
    table = c.name()
    p = Parsed("create_index", table=table, index_name=name, concurrently=conc)
    p.actions.append(Action("index", detail={"unique": unique}))
    return p


def _parse_create_table(c: Cursor) -> Parsed:
    c.accept("IF", "NOT", "EXISTS")
    table = c.name()
    p = Parsed("create_table", table=table)
    rest = c.rest()
    if rest and rest[0].text == "(":
        inner, _ = _paren_group(rest, 0)
        for part in split_top_level(inner):
            if part[0].upper in ("CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "EXCLUDE", "LIKE"):
                continue
            p.actions.append(Action("column", column=ident(part[0]), detail=_column_def(part)))
    return p


def _names_list(c: Cursor) -> list[str]:
    out: list[str] = []
    while not c.done():
        c.accept("ONLY")
        n = c.name()
        if n is None:
            break
        out.append(n)
        if c.peek() is not None and c.peek().text == "*":
            c.i += 1
        if c.peek() is not None and c.peek().text == ",":
            c.i += 1
            continue
        break
    return out


def _has_top_level_word(toks: list[Token], word: str) -> bool:
    depth = 0
    for t in toks:
        if t.kind == PUNCT and t.text == "(":
            depth += 1
        elif t.kind == PUNCT and t.text == ")":
            depth -= 1
        elif depth == 0 and t.upper == word:
            return True
    return False


def parse(st: Statement) -> Parsed:
    toks = st.tokens
    c = Cursor(toks)
    if c.accept("CREATE"):
        unique = c.accept("UNIQUE")
        if c.accept("INDEX"):
            return _parse_create_index(c, unique)
        c.accept("OR", "REPLACE")
        for w in ("GLOBAL", "LOCAL", "TEMPORARY", "TEMP", "UNLOGGED"):
            c.accept(w)
        if c.accept("TABLE"):
            return _parse_create_table(c)
        if c.up() in ("FUNCTION", "PROCEDURE"):
            return Parsed("create_function")
        return Parsed("create_other")
    if c.accept("DROP"):
        if c.accept("INDEX"):
            conc = c.accept("CONCURRENTLY")
            c.accept("IF", "EXISTS")
            return Parsed("drop_index", index_name=c.name(), concurrently=conc)
        if c.accept("TABLE"):
            c.accept("IF", "EXISTS")
            names = _names_list(c)
            return Parsed("drop_table", table=names[0] if names else None, tables=names)
        return Parsed("drop_other")
    if c.accept("ALTER", "TABLE"):
        return _parse_alter_table(c)
    if c.accept("ALTER", "INDEX"):
        return Parsed("alter_index")
    if c.accept("TRUNCATE"):
        c.accept("TABLE")
        names = _names_list(c)
        return Parsed("truncate", table=names[0] if names else None, tables=names)
    if c.accept("VACUUM"):
        words = [t.upper for t in toks]
        full = "FULL" in words
        rest = toks[1:]
        if rest and rest[0].text == "(":
            _, after = _paren_group(rest, 0)
            c.i = 1 + after
        else:
            while c.up() in ("FULL", "FREEZE", "VERBOSE", "ANALYZE"):
                c.i += 1
        names = _names_list(c)
        return Parsed("vacuum", table=names[0] if names else None, tables=names, full=full)
    if c.accept("CLUSTER"):
        c.accept("VERBOSE")
        return Parsed("cluster", table=c.name())
    if c.accept("REINDEX"):
        if c.peek() is not None and c.peek().text == "(":
            _, after = _paren_group(toks, 1)
            c.i = after
        target = c.up()
        c.i += 1
        conc = c.accept("CONCURRENTLY")
        name = c.name()
        return Parsed("reindex", table=name if target == "TABLE" else None, index_name=name if target == "INDEX" else None, concurrently=conc, target=target)
    if c.accept("UPDATE"):
        c.accept("ONLY")
        table = c.name()
        return Parsed("update", table=table, has_where=_has_top_level_word(toks, "WHERE"))
    if c.accept("DELETE", "FROM"):
        c.accept("ONLY")
        table = c.name()
        return Parsed("delete", table=table, has_where=_has_top_level_word(toks, "WHERE"))
    if c.accept("INSERT", "INTO"):
        return Parsed("insert", table=c.name())
    if c.accept("LOCK"):
        c.accept("TABLE")
        names = _names_list(c)
        mode = "ACCESS EXCLUSIVE"
        words = [t.upper for t in toks]
        if "IN" in words and "MODE" in words:
            mode = " ".join(words[words.index("IN") + 1 : words.index("MODE")])
        return Parsed("lock", table=names[0] if names else None, tables=names, lock_mode=mode)
    if c.up() == "SET" or c.up() == "RESET":
        is_reset = c.up() == "RESET"
        c.i += 1
        local = c.accept("LOCAL")
        c.accept("SESSION")
        name = c.name()
        if is_reset:
            return Parsed("set", setting=name, value=None, is_local=local)
        if c.peek() is not None and (c.peek().text == "=" or c.up() == "TO"):
            c.i += 1
        rest = c.rest()
        val = " ".join(t.text for t in rest)
        if rest and rest[0].kind == STRING:
            val = rest[0].text[1:-1]
        return Parsed("set", setting=name, value=val, is_local=local)
    if c.accept("SELECT") and len(toks) >= 2:
        # SELECT set_config('lock_timeout', '5s', false)
        words = [t.upper for t in toks]
        if "SET_CONFIG" in words:
            strings = [t.text[1:-1] for t in toks if t.kind == STRING]
            if len(strings) >= 2:
                is_local = "TRUE" in words
                return Parsed("set", setting=strings[0].lower(), value=strings[1], is_local=is_local)
        return Parsed("select")
    if c.up() in ("BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT"):
        return Parsed("transaction")
    if c.up() == "DO":
        return Parsed("do")
    return Parsed("other")


def timeout_ms(value: str | None) -> int | None:
    """Convert a Postgres duration setting ('5s', '500', '1min') to milliseconds."""
    if value is None:
        return None
    v = value.strip().strip("'").strip().lower().replace(" ", "")
    units = [("ms", 1), ("us", 0.001), ("min", 60_000), ("s", 1000), ("h", 3_600_000), ("d", 86_400_000)]
    num, factor = v, 1.0
    for suffix, mult in units:
        if v.endswith(suffix):
            num, factor = v[: -len(suffix)], mult
            break
    try:
        return int(float(num) * factor)
    except ValueError:
        return None

