"""Split a migration script into statements and track transaction blocks."""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from .lexer import COMMENT, META, SEMI, WORD, Token, normalize_source, tokenize

_TX_OPEN = {("BEGIN",), ("START", "TRANSACTION")}
_TX_CLOSE = {"COMMIT", "END", "ROLLBACK", "ABORT"}


@dataclass
class Statement:
    index: int
    text: str
    tokens: list[Token]  # significant tokens only
    line: int
    col: int
    end_line: int
    end_col: int
    comments: list[str] = field(default_factory=list)
    in_transaction: bool = False
    tx_block: int | None = None
    terminated: bool = True
    unterminated_token: bool = False

    @property
    def words(self) -> list[str]:
        return [t.upper for t in self.tokens]


@dataclass
class Note:
    line: int
    col: int
    message: str


@dataclass
class SplitResult:
    statements: list[Statement]
    notes: list[Note]
    source: str


class _LineMap:
    def __init__(self, text: str) -> None:
        self.starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]

    def pos(self, offset: int) -> tuple[int, int]:
        line = bisect.bisect_right(self.starts, offset) - 1
        return line + 1, offset - self.starts[line] + 1


def _is_routine_header(sig: list[Token]) -> bool:
    w = [t.upper for t in sig[:5]]
    if not w or w[0] != "CREATE":
        return False
    rest = w[1:]
    if rest[:2] == ["OR", "REPLACE"]:
        rest = rest[2:]
    return bool(rest) and rest[0] in ("FUNCTION", "PROCEDURE")


def _tx_kind(sig: list[Token]) -> str | None:
    w = [t.upper for t in sig[:3]]
    if not w:
        return None
    if w[0] == "BEGIN" and (len(w) == 1 or w[1] in ("", "TRANSACTION", "WORK", "ISOLATION", "READ")):
        return "open"
    if tuple(w[:2]) == ("START", "TRANSACTION"):
        return "open"
    if w[0] in _TX_CLOSE:
        # ROLLBACK TO SAVEPOINT keeps the transaction open; COMMIT/ROLLBACK PREPARED is 2PC.
        if w[0] == "ROLLBACK" and len(w) > 1 and w[1] in ("TO", "PREPARED"):
            return None
        if w[0] == "COMMIT" and len(w) > 1 and w[1] == "PREPARED":
            return None
        return "close"
    return None


def split_sql(raw: str) -> SplitResult:
    """Split SQL text into statements. Input may contain a BOM and CRLF endings."""
    text = normalize_source(raw)
    toks = tokenize(text)
    lines = _LineMap(text)
    statements: list[Statement] = []
    notes: list[Note] = []

    sig: list[Token] = []
    comments: list[str] = []
    atomic_depth = 0
    in_tx = False
    tx_id = 0

    def flush(terminator: Token | None) -> None:
        nonlocal sig, comments, in_tx, tx_id, atomic_depth
        if not sig:
            comments = [] if terminator is not None and terminator.kind == SEMI else comments
            return
        first, last = sig[0], sig[-1]
        line, col = lines.pos(first.start)
        end_line, end_col = lines.pos(max(last.end - 1, last.start))
        kind = _tx_kind(sig)
        st = Statement(
            index=len(statements),
            text=text[first.start : last.end],
            tokens=sig,
            line=line,
            col=col,
            end_line=end_line,
            end_col=end_col,
            comments=comments,
            terminated=terminator is not None,
            unterminated_token=any(t.unterminated for t in sig),
        )
        if kind == "open":
            if in_tx:
                notes.append(Note(line, col, "BEGIN inside an open transaction block (PostgreSQL warns and ignores it)"))
            else:
                in_tx, tx_id = True, tx_id + 1
            st.in_transaction, st.tx_block = True, tx_id
        elif kind == "close":
            st.in_transaction, st.tx_block = in_tx, tx_id if in_tx else None
            in_tx = False
        elif in_tx:
            st.in_transaction, st.tx_block = True, tx_id
        statements.append(st)
        sig, comments, atomic_depth = [], [], 0

    for tok in toks:
        if tok.kind == COMMENT:
            comments.append(tok.text)
            if tok.unterminated:
                line, col = lines.pos(tok.start)
                notes.append(Note(line, col, "unterminated block comment runs to end of file"))
            continue
        if tok.kind == META:
            line, col = lines.pos(tok.start)
            word = tok.text.split()[0] if tok.text.split() else "\\"
            notes.append(Note(line, col, f"psql meta-command {word} skipped"))
            flush(tok if sig else None)
            continue
        if not tok.significant:
            continue
        if tok.kind == SEMI and atomic_depth == 0:
            flush(tok)
            continue
        if tok.unterminated:
            line, col = lines.pos(tok.start)
            notes.append(Note(line, col, f"unterminated {tok.kind} literal runs to end of file"))
        sig.append(tok)
        # SQL-standard routine bodies (BEGIN ATOMIC ... END) contain bare semicolons.
        if tok.kind == WORD and _is_routine_header(sig):
            u = tok.upper
            if (u == "ATOMIC" and len(sig) >= 2 and sig[-2].upper == "BEGIN") or (atomic_depth and u == "CASE"):
                atomic_depth += 1
            elif atomic_depth and u == "END":
                atomic_depth -= 1
    flush(None)
    if statements and not statements[-1].terminated:
        st = statements[-1]
        notes.append(Note(st.line, st.col, "last statement has no terminating semicolon"))
    if in_tx:
        notes.append(Note(lines.pos(len(text))[0], 1, "transaction block opened with BEGIN is never committed"))
    return SplitResult(statements, notes, text)
