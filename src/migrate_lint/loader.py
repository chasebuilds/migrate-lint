"""Find migration files and put them in apply order.

Supported layouts:
  * plain numbered files: 0001_create_books.sql, 20240105120000_add_index.sql
  * Flyway: V1__init.sql, V1_1__add.sql, R__view.sql (repeatables last), U*.sql undo
  * folder per migration: 20240105_add_index/up.sql (or migration.sql); down.sql skipped
Anything else is sorted by natural order of its relative path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_FLYWAY = re.compile(r"^([VUR])(\d+(?:[._]\d+)*)?__(.+)\.sql$", re.IGNORECASE)
_DOWN_NAMES = {"down.sql", "rollback.sql", "revert.sql"}
_DOWN_SUFFIX = re.compile(r"[._-](down|rollback|revert)\.sql$", re.IGNORECASE)
_NUM = re.compile(r"(\d+)")


@dataclass
class MigrationFile:
    path: Path
    display: str
    layout: str
    text: str


def _natural(s: str) -> list:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in _NUM.split(s) if p]


def is_down(path: Path) -> bool:
    name = path.name.lower()
    if name in _DOWN_NAMES or _DOWN_SUFFIX.search(name):
        return True
    m = _FLYWAY.match(path.name)
    return bool(m and m.group(1).upper() == "U")


def layout_of(path: Path) -> str:
    m = _FLYWAY.match(path.name)
    if m:
        return "flyway"
    if path.name.lower() in ("up.sql", "migration.sql", "down.sql"):
        return "folder"
    if _NUM.match(path.name):
        return "numbered"
    return "plain"


def sort_key(rel: Path) -> tuple:
    m = _FLYWAY.match(rel.name)
    if m:
        kind = m.group(1).upper()
        if kind == "R":
            return (2, _natural(m.group(3)))
        version = [int(x) for x in re.split(r"[._]", m.group(2) or "0")]
        return (0, [(0, v, "") for v in version], _natural(str(rel.parent)))
    if rel.name.lower() in ("up.sql", "migration.sql", "down.sql"):
        return (0, _natural(str(rel.parent).replace("\\", "/")), rel.name.lower())
    return (0, _natural(str(rel).replace("\\", "/")))


def read_sql(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def discover(paths: list[str | Path], include_down: bool = False) -> list[MigrationFile]:
    out: list[MigrationFile] = []
    seen: set[Path] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            found = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() == ".sql"]
            found.sort(key=lambda f: sort_key(f.relative_to(p)))
            for f in found:
                if not include_down and is_down(f):
                    continue
                res = f.resolve()
                if res in seen:
                    continue
                seen.add(res)
                rel = f.relative_to(p)
                # keep the path as given so SARIF URIs stay relative to where the tool ran
                display = (p / rel).as_posix()
                out.append(MigrationFile(f, display, layout_of(f), read_sql(f)))
        elif p.is_file():
            res = p.resolve()
            if res in seen:
                continue
            seen.add(res)
            out.append(MigrationFile(p, p.as_posix(), layout_of(p), read_sql(p)))
        else:
            raise FileNotFoundError(str(p))
    return out
