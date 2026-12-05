"""Optional TOML configuration."""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .parser import timeout_ms

DEFAULT_PG_VERSION = 14
DEFAULT_LARGE_ROWS = 1_000_000


class ConfigError(ValueError):
    pass


@dataclass
class IgnoreRule:
    rule: str
    reason: str
    path: str | None = None
    table: str | None = None

    def matches(self, rule_id: str, path: str, table: str | None) -> bool:
        if self.rule not in (rule_id, "*"):
            return False
        if self.path and not fnmatch.fnmatch(path.replace("\\", "/"), self.path.replace("\\", "/")):
            return False
        return not (self.table and (table is None or not _same_table(self.table, table)))


def _bare(name: str) -> str:
    return name.lower().rsplit(".", 1)[-1]


def _same_table(a: str, b: str) -> bool:
    return a.lower() == b.lower() or (_bare(a) == _bare(b) and ("." not in a or "." not in b))


@dataclass
class Config:
    postgres_version: int = DEFAULT_PG_VERSION
    large_table_rows: int = DEFAULT_LARGE_ROWS
    tables: dict[str, int] = field(default_factory=dict)
    runner_lock_timeout_ms: int | None = None
    runner_statement_timeout_ms: int | None = None
    max_lock_timeout_ms: int | None = None
    require_lock_timeout: bool = True
    assume_transaction: bool = False
    include_down: bool = False
    volatile_functions: set[str] = field(default_factory=set)
    ignores: list[IgnoreRule] = field(default_factory=list)
    source: str | None = None

    def rows(self, table: str | None) -> int | None:
        if not table:
            return None
        t = table.lower()
        if t in self.tables:
            return self.tables[t]
        bare = _bare(t)
        for name, rows in self.tables.items():
            if _bare(name) == bare and ("." not in name or "." not in t):
                return rows
        return None

    def size_class(self, table: str | None) -> str:
        rows = self.rows(table)
        if rows is None:
            return "unknown"
        return "large" if rows >= self.large_table_rows else "small"

    def ignored(self, rule_id: str, path: str, table: str | None) -> IgnoreRule | None:
        for ig in self.ignores:
            if ig.matches(rule_id, path, table):
                return ig
        return None


def _duration(value: object, key: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConfigError(f"{key}: expected a duration, got a boolean")
    if isinstance(value, int | float):
        return int(value)
    ms = timeout_ms(str(value))
    if ms is None:
        raise ConfigError(f"{key}: cannot read duration {value!r}")
    return ms


def from_dict(data: dict, source: str | None = None) -> Config:
    cfg = Config(source=source)
    known = {"postgres_version", "large_table_rows", "tables", "timeouts", "migrations", "volatile_functions", "ignore"}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"unknown config keys: {', '.join(sorted(unknown))}")
    if "postgres_version" in data:
        v = data["postgres_version"]
        try:
            cfg.postgres_version = int(str(v).split(".")[0])
        except ValueError as exc:
            raise ConfigError(f"postgres_version: cannot read {v!r}") from exc
    if "large_table_rows" in data:
        cfg.large_table_rows = int(data["large_table_rows"])
    for name, val in (data.get("tables") or {}).items():
        rows = val.get("rows") if isinstance(val, dict) else val
        if not isinstance(rows, int) or isinstance(rows, bool) or rows < 0:
            raise ConfigError(f"tables.{name}: rows must be a non-negative integer")
        cfg.tables[str(name).lower()] = rows
    t = data.get("timeouts") or {}
    cfg.runner_lock_timeout_ms = _duration(t.get("lock_timeout"), "timeouts.lock_timeout")
    cfg.runner_statement_timeout_ms = _duration(t.get("statement_timeout"), "timeouts.statement_timeout")
    cfg.max_lock_timeout_ms = _duration(t.get("max_lock_timeout"), "timeouts.max_lock_timeout")
    cfg.require_lock_timeout = bool(t.get("require_lock_timeout", True))
    m = data.get("migrations") or {}
    cfg.assume_transaction = bool(m.get("assume_transaction", False))
    cfg.include_down = bool(m.get("include_down", False))
    cfg.volatile_functions = {str(f).lower() for f in data.get("volatile_functions") or []}
    for i, ig in enumerate(data.get("ignore") or []):
        if not isinstance(ig, dict) or "rule" not in ig:
            raise ConfigError(f"ignore[{i}]: needs a rule id")
        reason = str(ig.get("reason", "")).strip()
        if not reason:
            raise ConfigError(f"ignore[{i}] ({ig['rule']}): a reason is required")
        cfg.ignores.append(IgnoreRule(str(ig["rule"]).upper(), reason, ig.get("path"), ig.get("table")))
    return cfg


def load(path: str | Path | None = None, search_from: Path | None = None) -> Config:
    """Load config from an explicit path, else migrate-lint.toml or pyproject [tool.migrate-lint]."""
    if path is not None:
        p = Path(path)
        with p.open("rb") as fh:
            data = tomllib.load(fh)
        if p.name == "pyproject.toml":
            data = data.get("tool", {}).get("migrate-lint", {})
        return from_dict(data, str(p))
    base = search_from or Path.cwd()
    cand = base / "migrate-lint.toml"
    if cand.is_file():
        return load(cand)
    pp = base / "pyproject.toml"
    if pp.is_file():
        with pp.open("rb") as fh:
            data = tomllib.load(fh)
        section = data.get("tool", {}).get("migrate-lint")
        if section is not None:
            return from_dict(section, str(pp))
    return Config()
