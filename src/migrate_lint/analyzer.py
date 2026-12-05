"""Run the rules over an ordered list of migration files."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .config import Config
from .lexer import PUNCT, QIDENT, WORD
from .loader import MigrationFile
from .parser import Action, Parsed, parse, timeout_ms
from .rules import (
    ERROR,
    INFO,
    RULES,
    SERIAL_TYPES,
    VOLATILE_FUNCTIONS,
    WARNING,
    WRITE_BLOCKING,
)
from .splitter import Note, Statement, split_sql

_DIRECTIVE = re.compile(r"migrate-lint:\s*(ignore-file|ignore)\s+([A-Za-z0-9_,\s*]+?)(?:\s+(?:--|reason:)\s*(.*))?\s*(?:\*/)?$", re.IGNORECASE | re.MULTILINE)
_COMBINABLE = {"add_column", "drop_column", "alter_type", "set_default", "drop_default", "set_not_null", "drop_not_null"}


@dataclass
class Finding:
    rule: str
    name: str
    severity: str
    path: str
    line: int
    col: int
    end_line: int
    end_col: int
    message: str
    lock: str
    safe: str
    table: str | None = None
    snippet: str = ""
    suppressed: str | None = None
    suppressed_by: str | None = None  # "inline" or "config"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FileReport:
    path: str
    layout: str
    statements: int
    transactions: int
    notes: list[Note] = field(default_factory=list)


@dataclass
class Report:
    files: list[FileReport]
    findings: list[Finding]
    config: Config

    @property
    def active(self) -> list[Finding]:
        return [f for f in self.findings if not f.suppressed]

    @property
    def suppressed(self) -> list[Finding]:
        return [f for f in self.findings if f.suppressed]

    def counts(self) -> dict[str, int]:
        out = {ERROR: 0, WARNING: 0, INFO: 0}
        for f in self.active:
            out[f.severity] += 1
        return out


def _snippet(text: str, limit: int = 160) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 3] + "..."


def _directives(comments: list[str]) -> list[tuple[str, set[str], str]]:
    out = []
    for c in comments:
        for m in _DIRECTIVE.finditer(c):
            ids = {x.strip().upper() for x in re.split(r"[,\s]+", m.group(2)) if x.strip()}
            out.append((m.group(1).lower(), ids, (m.group(3) or "").strip()))
    return out


def _is_volatile(tokens: list, extra: set[str]) -> str | None:
    funcs = VOLATILE_FUNCTIONS | extra
    for i, t in enumerate(tokens):
        if t.kind in (WORD, QIDENT) and i + 1 < len(tokens) and tokens[i + 1].kind == PUNCT and tokens[i + 1].text == "(":
            name = t.text.strip('"').lower()
            if name in funcs:
                return name + "()"
    return None


def _not_null_check_column(action: Action) -> str | None:
    """Column name if a CHECK is exactly `col IS NOT NULL` (parentheses allowed)."""
    toks = [t for t in action.detail.get("check_tokens", []) if not (t.kind == PUNCT and t.text in "()")]
    if len(toks) == 4 and [t.upper for t in toks[1:]] == ["IS", "NOT", "NULL"]:
        t = toks[0]
        return t.text.strip('"') if t.kind == QIDENT else t.text.lower()
    return None


def _strip_null(default: str | None) -> bool:
    return default is not None and default.strip().upper() not in ("NULL", "NULL::TEXT", "")


class _State:
    """Facts the rules need. Created tables and indexes count as new only inside
    the file that creates them: an earlier file in the directory has probably
    been applied long ago and the table may hold data by now. Validated
    constraints carry across files."""

    def __init__(self) -> None:
        self.created_tables: set[str] = set()
        self.created_indexes: set[str] = set()
        self.not_null_checks: dict[str, tuple[str, str, bool]] = {}  # name -> (table, col, valid)
        self.proven_not_null: set[tuple[str, str]] = set()

    def is_new(self, table: str | None) -> bool:
        if not table:
            return False
        t = table.lower()
        return t in self.created_tables or t.rsplit(".", 1)[-1] in {x.rsplit(".", 1)[-1] for x in self.created_tables}


def _table_lock(p: Parsed) -> str | None:
    """Strongest lock the statement takes on its target table (None if it does not block writes)."""
    k = p.kind
    if k == "create_index" and not p.concurrently:
        return "SHARE"
    if k == "drop_index" and not p.concurrently:
        return "ACCESS EXCLUSIVE"
    if k in ("drop_table", "truncate", "cluster") or (k == "vacuum" and p.full):
        return "ACCESS EXCLUSIVE"
    if k == "reindex" and not p.concurrently:
        return "SHARE"
    if k == "lock":
        return p.lock_mode if p.lock_mode in WRITE_BLOCKING else None
    if k == "alter_table":
        kinds = {a.kind for a in p.actions}
        if kinds <= {"validate_constraint"}:
            return None
        fk_only = all(a.kind == "add_constraint" and a.detail.get("type") == "FOREIGN KEY" for a in p.actions)
        return "SHARE ROW EXCLUSIVE" if fk_only else "ACCESS EXCLUSIVE"
    return None


class Linter:
    def __init__(self, config: Config) -> None:
        self.cfg = config
        self.state = _State()
        self.findings: list[Finding] = []
        self.files: list[FileReport] = []

    # ------------------------------------------------------------------ helpers
    def _emit(self, rule_id: str, path: str, st: Statement, message: str, table: str | None = None,
              severity: str | None = None, file_ignores: dict[str, str] | None = None,
              line_ignores: dict[str, str] | None = None) -> None:
        rule = RULES[rule_id]
        sev = severity or rule.severity
        if rule.size_sensitive and severity is None:
            size = self.cfg.size_class(table)
            if size == "large":
                sev = ERROR
                rows = self.cfg.rows(table)
                message += f" Table {table} is configured at {rows:,} rows (large)."
            elif size == "small":
                sev = INFO
                message += f" Table {table} is configured as small ({self.cfg.rows(table):,} rows)."
        suppressed = by = None
        for src in (line_ignores or {}, file_ignores or {}):
            reason = src.get(rule_id, src.get("*"))
            if reason is not None:
                suppressed, by = reason or "inline ignore (no reason given)", "inline"
                break
        if suppressed is None:
            ig = self.cfg.ignored(rule_id, path, table)
            if ig:
                suppressed, by = ig.reason, "config"
        self.findings.append(Finding(
            rule=rule_id, name=rule.name, severity=sev, path=path, line=st.line, col=st.col,
            end_line=st.end_line, end_col=st.end_col, message=message, lock=rule.lock, safe=rule.safe,
            table=table, snippet=_snippet(st.text), suppressed=suppressed, suppressed_by=by,
        ))

    # ------------------------------------------------------------------ main
    def lint_file(self, mf: MigrationFile) -> None:
        res = split_sql(mf.text)
        self.state.created_tables.clear()
        self.state.created_indexes.clear()
        stmts = res.statements
        parsed = [parse(s) for s in stmts]
        path = mf.display
        cfg = self.cfg
        file_ignores: dict[str, str] = {}
        for s in stmts:
            for kind, ids, reason in _directives(s.comments):
                if kind == "ignore-file":
                    for rid in ids:
                        file_ignores.setdefault(rid, reason)

        tx_ids = {s.tx_block for s in stmts if s.tx_block is not None}
        self.files.append(FileReport(path, mf.layout, len(stmts), len(tx_ids), list(res.notes)))

        for n in res.notes:
            if n.message.startswith("unterminated"):
                fake = Statement(-1, "", [], n.line, n.col, n.line, n.col)
                self._emit("ML900", path, fake, n.message[0].upper() + n.message[1:] + ".", file_ignores=file_ignores)

        session_lock: int | None = cfg.runner_lock_timeout_ms
        local_lock: int | None = None
        session_stmt: int | None = cfg.runner_statement_timeout_ms
        local_stmt: int | None = None
        missing_timeout_reported = False
        alters_by_table: dict[str, list[int]] = {}
        # transaction groups: explicit block id, or the whole file when the runner wraps it
        groups: dict[object, list[int]] = {}

        def in_tx(s: Statement) -> bool:
            return s.in_transaction or cfg.assume_transaction

        for i, (s, p) in enumerate(zip(stmts, parsed, strict=True)):
            line_ignores: dict[str, str] = {}
            for kind, ids, reason in _directives(s.comments):
                if kind == "ignore":
                    for rid in ids:
                        line_ignores[rid] = reason

            def emit(rule_id: str, message: str, table: str | None = None, severity: str | None = None,
                     _s: Statement = s, _li: dict = line_ignores) -> None:
                self._emit(rule_id, path, _s, message, table, severity, file_ignores, _li)

            key: object | None = s.tx_block if s.tx_block is not None else ("file" if cfg.assume_transaction else None)
            if key is not None:
                groups.setdefault(key, []).append(i)

            # transaction end clears SET LOCAL values
            if p.kind == "transaction" and s.words and s.words[0] in ("COMMIT", "END", "ROLLBACK", "ABORT"):
                local_lock = None
                local_stmt = None
                continue

            if p.kind == "set" and p.setting:
                name = p.setting.lower()
                ms = None if p.value is None else timeout_ms(p.value)
                if p.value is not None and p.value.strip().upper() == "DEFAULT":
                    ms = None
                if name == "lock_timeout":
                    if p.is_local:
                        local_lock = ms
                    else:
                        session_lock = ms if p.value is not None else cfg.runner_lock_timeout_ms
                elif name == "statement_timeout":
                    if p.is_local:
                        local_stmt = ms
                    else:
                        session_stmt = ms if p.value is not None else cfg.runner_statement_timeout_ms
                continue

            table = p.table
            is_new = self.state.is_new(table)
            lock = _table_lock(p)

            # ---- lock_timeout
            targets_existing = lock is not None and not (is_new or (p.kind == "drop_index" and p.index_name and p.index_name.lower() in self.state.created_indexes))
            if targets_existing and lock in WRITE_BLOCKING and cfg.require_lock_timeout:
                eff = local_lock if local_lock is not None else session_lock
                if not eff:
                    if not missing_timeout_reported:
                        emit("ML014", f"{lock} lock requested with no lock_timeout set; if it has to wait, queries on {table or 'the table'} queue behind it.", table)
                        missing_timeout_reported = True
                elif cfg.max_lock_timeout_ms is not None and eff > cfg.max_lock_timeout_ms:
                    emit("ML014", f"lock_timeout is {eff} ms, above the configured max of {cfg.max_lock_timeout_ms} ms.", table)

            k = p.kind
            if k == "create_table" and table:
                self.state.created_tables.add(table.lower())
            elif k == "create_index":
                if p.index_name:
                    self.state.created_indexes.add(p.index_name.lower())
                if p.concurrently:
                    if in_tx(s):
                        emit("ML002", "CREATE INDEX CONCURRENTLY cannot run inside a transaction block." + (" (assume_transaction is on: the runner wraps this file.)" if not s.in_transaction else ""), table)
                    eff_stmt = local_stmt if local_stmt is not None else session_stmt
                    if eff_stmt:
                        emit("ML022", f"statement_timeout is {eff_stmt} ms during a concurrent index build.", table)
                elif not is_new:
                    emit("ML001", f"CREATE INDEX on existing table {table} without CONCURRENTLY blocks writes for the whole build.", table)
            elif k == "drop_index":
                if p.concurrently:
                    if in_tx(s):
                        emit("ML002", "DROP INDEX CONCURRENTLY cannot run inside a transaction block.", None)
                elif not (p.index_name and p.index_name.lower() in self.state.created_indexes):
                    emit("ML003", f"DROP INDEX {p.index_name} without CONCURRENTLY takes ACCESS EXCLUSIVE on its table.", None)
            elif k == "reindex":
                if p.concurrently:
                    if in_tx(s):
                        emit("ML002", "REINDEX CONCURRENTLY cannot run inside a transaction block.", table)
                    eff_stmt = local_stmt if local_stmt is not None else session_stmt
                    if eff_stmt:
                        emit("ML022", f"statement_timeout is {eff_stmt} ms during a concurrent reindex.", table)
                else:
                    emit("ML019", f"REINDEX {p.target or ''} {p.index_name or table or ''} without CONCURRENTLY.".replace("  ", " "), table)
            elif k == "drop_table":
                for t in p.tables:
                    if not self.state.is_new(t):
                        emit("ML012", f"DROP TABLE {t}.", t)
            elif k == "truncate":
                for t in p.tables:
                    if not self.state.is_new(t):
                        emit("ML013", f"TRUNCATE {t} removes every row under ACCESS EXCLUSIVE.", t)
            elif k == "vacuum" and p.full:
                emit("ML018", f"VACUUM FULL {table or '(every table)'} rewrites under ACCESS EXCLUSIVE.", table)
            elif k == "cluster":
                emit("ML018", f"CLUSTER {table or '(every clustered table)'} rewrites under ACCESS EXCLUSIVE.", table)
            elif k == "lock" and p.lock_mode in WRITE_BLOCKING:
                emit("ML020", f"LOCK TABLE {', '.join(p.tables)} IN {p.lock_mode} MODE.", table)
            elif k in ("update", "delete") and not p.has_where and not is_new:
                emit("ML016", f"{k.upper()} on {table} without WHERE touches every row in one statement.", table)
            elif k == "alter_table":
                self._alter(p, s, i, is_new, emit, alters_by_table)

        # ---- combinable ALTERs
        for table, idxs in alters_by_table.items():
            if len(idxs) >= 2:
                lines = ", ".join(str(stmts[j].line) for j in idxs)
                s = stmts[idxs[1]]
                li = {rid: r for kind, ids, r in _directives(s.comments) if kind == "ignore" for rid in ids}
                self._emit("ML017", path, s, f"{len(idxs)} separate ALTER TABLE statements on {table} (lines {lines}) could be one statement.", table, None, file_ignores, li)

        # ---- DDL plus backfill in one transaction
        for key, idxs in groups.items():
            ddl = [j for j in idxs if parsed[j].kind != "transaction" and _table_lock(parsed[j]) in WRITE_BLOCKING
                   and not self._new_at(parsed[j])]
            dml = [j for j in idxs if parsed[j].kind in ("update", "delete")]
            if ddl and dml:
                first = stmts[ddl[0]]
                for j in dml:
                    s = stmts[j]
                    li = {rid: r for kind, ids, r in _directives(s.comments) if kind == "ignore" for rid in ids}
                    where = "the transaction" if key != "file" else "the runner's transaction (assume_transaction)"
                    self._emit("ML015", path, s,
                               f"{parsed[j].kind.upper()} on {parsed[j].table} runs in {where} that also holds {_table_lock(parsed[ddl[0]])} on {parsed[ddl[0]].table or 'a table'} (line {first.line}).",
                               parsed[j].table, None, file_ignores, li)

    def _new_at(self, p: Parsed) -> bool:
        return self.state.is_new(p.table)

    def _alter(self, p: Parsed, s: Statement, i: int, is_new: bool, emit, alters_by_table: dict) -> None:
        cfg = self.cfg
        table = p.table
        if not is_new and table and p.actions and all(a.kind in _COMBINABLE for a in p.actions):
            alters_by_table.setdefault(_norm(table), []).append(i)
        for a in p.actions:
            d = a.detail
            if a.kind == "rename_table":
                if table and table.lower() in self.state.created_tables:
                    self.state.created_tables.add((a.name or "").lower())
                elif not is_new:
                    emit("ML010", f"Renaming table {table} to {a.name} breaks code still using the old name.", table)
                continue
            if is_new:
                if a.kind == "add_constraint":
                    self._record_check(a, table)
                continue
            if a.kind == "add_column":
                col = a.column
                default = d.get("default")
                vol = _is_volatile(d.get("default_tokens", []), cfg.volatile_functions)
                typ = (d.get("type") or "").split("(")[0].strip()
                reason = None
                if vol:
                    reason = f"volatile default {vol}"
                elif typ in SERIAL_TYPES:
                    reason = f"{typ} column (default nextval())"
                elif d.get("identity"):
                    reason = "identity column"
                elif d.get("generated_stored"):
                    reason = "stored generated column"
                elif cfg.postgres_version < 11 and _strip_null(default):
                    reason = f"non-null default on PostgreSQL {cfg.postgres_version} (before 11 every non-null default rewrites)"
                if reason:
                    emit("ML008", f"ADD COLUMN {col} on {table} with {reason} rewrites the whole table.", table)
                if d.get("not_null") and not _strip_null(default) and not d.get("identity") and typ not in SERIAL_TYPES and not d.get("generated_stored"):
                    emit("ML009", f"ADD COLUMN {col} NOT NULL with no default fails if {table} has rows.", table)
            elif a.kind == "alter_type":
                emit("ML004", f"ALTER COLUMN {a.column} TYPE {d.get('type')} on {table} normally rewrites the table and its indexes.", table)
            elif a.kind == "set_not_null":
                key = (_norm(table), (a.column or "").lower())
                if key in self.state.proven_not_null and cfg.postgres_version >= 12:
                    continue
                extra = ""
                if key in self.state.proven_not_null:
                    extra = f" A validated CHECK exists, but PostgreSQL {cfg.postgres_version} still scans (the skip arrived in 12)."
                emit("ML005", f"SET NOT NULL on {table}.{a.column} scans the table under ACCESS EXCLUSIVE.{extra}", table)
            elif a.kind == "add_constraint":
                ctype = d.get("type")
                self._record_check(a, table)
                if ctype == "FOREIGN KEY" and not d.get("not_valid"):
                    emit("ML006", f"FOREIGN KEY {a.name or ''} on {table} references {d.get('ref_table')} without NOT VALID; both tables are locked against writes during validation.".replace("  ", " "), table)
                elif ctype in ("CHECK", "NOT NULL") and not d.get("not_valid"):
                    emit("ML007", f"{ctype} constraint {a.name or ''} on {table} added without NOT VALID scans the table under ACCESS EXCLUSIVE.".replace("  ", " "), table)
                elif ctype in ("UNIQUE", "PRIMARY KEY") and not d.get("using_index"):
                    emit("ML021", f"ADD {ctype} on {table} builds an index under ACCESS EXCLUSIVE.", table)
            elif a.kind == "validate_constraint":
                rec = self.state.not_null_checks.get((a.name or "").lower())
                if rec:
                    t, col, _ = rec
                    self.state.not_null_checks[(a.name or "").lower()] = (t, col, True)
                    self.state.proven_not_null.add((t, col))
            elif a.kind == "rename_column":
                emit("ML010", f"Renaming column {table}.{a.column} to {d.get('new')} breaks code still using the old name.", table)
            elif a.kind == "drop_column":
                emit("ML011", f"DROP COLUMN {table}.{a.column}: code from the previous release may still use it.", table)

    def _record_check(self, a: Action, table: str | None) -> None:
        if a.detail.get("type") != "CHECK" or not a.name:
            return
        col = _not_null_check_column(a)
        if col:
            valid = not a.detail.get("not_valid")
            self.state.not_null_checks[a.name.lower()] = (_norm(table), col.lower(), valid)
            if valid:
                self.state.proven_not_null.add((_norm(table), col.lower()))


def _norm(table: str | None) -> str:
    return (table or "").lower().rsplit(".", 1)[-1]


def lint(files: list[MigrationFile], config: Config | None = None) -> Report:
    cfg = config or Config()
    linter = Linter(cfg)
    for mf in files:
        linter.lint_file(mf)
    return Report(linter.files, linter.findings, cfg)


def lint_text(sql: str, config: Config | None = None, path: str = "<memory>") -> Report:
    return lint([MigrationFile(path=None, display=path, layout="plain", text=sql)], config)  # type: ignore[arg-type]
