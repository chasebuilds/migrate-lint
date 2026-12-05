"""Tokenizer for PostgreSQL migration scripts.

It knows enough of the lexical grammar to split statements safely: quoted
strings (standard, E'' escape strings, U&''), quoted identifiers, dollar
quotes with tags, line comments, nested block comments and psql
meta-commands. It does not try to understand expressions.
"""

from __future__ import annotations

from dataclasses import dataclass

WS = "ws"
COMMENT = "comment"
WORD = "word"
QIDENT = "qident"
STRING = "string"
DOLLAR = "dollar"
NUMBER = "number"
PARAM = "param"
SEMI = "semi"
META = "meta"
PUNCT = "punct"

_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_CHARS = _IDENT_START | set("0123456789$")


def _is_ident_start(c: str) -> bool:
    return c in _IDENT_START or (ord(c) > 127 and c.isalpha())


def _is_ident_char(c: str) -> bool:
    return c in _IDENT_CHARS or (ord(c) > 127 and c.isalnum())


@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    start: int
    end: int
    unterminated: bool = False

    @property
    def upper(self) -> str:
        return self.text.upper() if self.kind == WORD else ""

    @property
    def significant(self) -> bool:
        return self.kind not in (WS, COMMENT)


def normalize_source(text: str) -> str:
    """Strip a UTF-8 BOM and turn CRLF / lone CR line endings into LF."""
    if text.startswith("﻿"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _scan_quoted(text: str, i: int, quote: str, backslash: bool) -> tuple[int, bool]:
    """Return (end index, terminated) for a quoted run starting at text[i] == quote."""
    n = len(text)
    j = i + 1
    while j < n:
        c = text[j]
        if backslash and c == "\\":
            j += 2
            continue
        if c == quote:
            if j + 1 < n and text[j + 1] == quote:
                j += 2
                continue
            return j + 1, True
        j += 1
    return n, False


def _dollar_tag(text: str, i: int) -> str | None:
    """If text[i] starts a dollar-quote opener ($$ or $tag$), return the opener."""
    n = len(text)
    j = i + 1
    if j < n and text[j] == "$":
        return "$$"
    if j < n and _is_ident_start(text[j]):
        k = j + 1
        while k < n and (_is_ident_char(text[k]) and text[k] != "$"):
            k += 1
        if k < n and text[k] == "$":
            return text[i : k + 1]
    return None


def tokenize(text: str) -> list[Token]:
    """Tokenize already-normalized SQL text. Never raises; marks unterminated runs."""
    toks: list[Token] = []
    n = len(text)
    i = 0

    def emit(kind: str, start: int, end: int, unterminated: bool = False) -> None:
        toks.append(Token(kind, text[start:end], start, end, unterminated))

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c.isspace():
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            emit(WS, i, j)
            i = j
        elif c == "-" and nxt == "-":
            j = text.find("\n", i)
            j = n if j < 0 else j
            emit(COMMENT, i, j)
            i = j
        elif c == "/" and nxt == "*":
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif text.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            emit(COMMENT, i, j, unterminated=depth > 0)
            i = j
        elif c == "'":
            j, ok = _scan_quoted(text, i, "'", backslash=False)
            emit(STRING, i, j, unterminated=not ok)
            i = j
        elif c in "eE" and nxt == "'" and not (i > 0 and _is_ident_char(text[i - 1])):
            j, ok = _scan_quoted(text, i + 1, "'", backslash=True)
            emit(STRING, i, j, unterminated=not ok)
            i = j
        elif c in "uU" and nxt == "&" and i + 2 < n and text[i + 2] in "'\"" and not (
            i > 0 and _is_ident_char(text[i - 1])
        ):
            q = text[i + 2]
            j, ok = _scan_quoted(text, i + 2, q, backslash=False)
            emit(STRING if q == "'" else QIDENT, i, j, unterminated=not ok)
            i = j
        elif c == '"':
            j, ok = _scan_quoted(text, i, '"', backslash=False)
            emit(QIDENT, i, j, unterminated=not ok)
            i = j
        elif c == "$" and not (i > 0 and _is_ident_char(text[i - 1])):
            tag = _dollar_tag(text, i)
            if tag:
                close = text.find(tag, i + len(tag))
                if close < 0:
                    emit(DOLLAR, i, n, unterminated=True)
                    i = n
                else:
                    end = close + len(tag)
                    emit(DOLLAR, i, end)
                    i = end
            elif nxt.isdigit():
                j = i + 1
                while j < n and text[j].isdigit():
                    j += 1
                emit(PARAM, i, j)
                i = j
            else:
                emit(PUNCT, i, i + 1)
                i += 1
        elif c == "\\":
            # psql meta-command: runs to end of line. Mid-statement ones such as
            # \g or \gexec also end the current statement in psql.
            j = text.find("\n", i)
            j = n if j < 0 else j
            emit(META, i, j)
            i = j
        elif c == ";":
            emit(SEMI, i, i + 1)
            i += 1
        elif _is_ident_start(c):
            j = i + 1
            while j < n and _is_ident_char(text[j]):
                j += 1
            emit(WORD, i, j)
            i = j
        elif c.isdigit() or (c == "." and nxt.isdigit()):
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "._"):
                j += 1
            emit(NUMBER, i, j)
            i = j
        else:
            emit(PUNCT, i, i + 1)
            i += 1
    return toks
