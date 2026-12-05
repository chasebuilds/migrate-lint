"""Rule catalog. Lock modes and version notes are summarized from the PostgreSQL
documentation pages listed in README.md (current docs, version 19, plus the
version 11, 12, 17 and 18 pages where a rule depends on the server version)."""

from __future__ import annotations

from dataclasses import dataclass

ERROR, WARNING, INFO = "error", "warning", "info"
SEVERITY_ORDER = {INFO: 0, WARNING: 1, ERROR: 2}

DOC_LOCKING = "https://www.postgresql.org/docs/current/explicit-locking.html"
DOC_ALTER = "https://www.postgresql.org/docs/current/sql-altertable.html"
DOC_CREATE_INDEX = "https://www.postgresql.org/docs/current/sql-createindex.html"
DOC_DROP_INDEX = "https://www.postgresql.org/docs/current/sql-dropindex.html"
DOC_REINDEX = "https://www.postgresql.org/docs/current/sql-reindex.html"
DOC_CLIENT = "https://www.postgresql.org/docs/current/runtime-config-client.html"
DOC_PG11 = "https://www.postgresql.org/docs/release/11.0/"


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    severity: str
    lock: str
    summary: str
    why: str
    safe: str
    size_sensitive: bool = False
    docs: tuple[str, ...] = ()


_RULES = [
    Rule(
        "ML001", "create-index-not-concurrent", WARNING, "SHARE on the table (blocks INSERT/UPDATE/DELETE, allows reads)",
        "CREATE INDEX without CONCURRENTLY on an existing table.",
        "A plain CREATE INDEX locks the table against writes for the whole build. On a large table that is minutes of failed or queued writes.",
        "CREATE INDEX CONCURRENTLY idx ON t (col);  -- outside any transaction block\n"
        "-- if it fails it leaves an INVALID index: DROP INDEX CONCURRENTLY idx; then retry",
        size_sensitive=True, docs=(DOC_LOCKING, DOC_CREATE_INDEX),
    ),
    Rule(
        "ML002", "concurrently-in-transaction", ERROR, "n/a (statement fails)",
        "CREATE INDEX / DROP INDEX / REINDEX CONCURRENTLY inside a transaction block.",
        "PostgreSQL refuses to run the CONCURRENTLY forms inside a transaction block, so the migration fails. Many runners (Flyway, Rails, Django) wrap each migration in a transaction by default.",
        "Put the concurrent statement in its own migration that runs outside a transaction\n"
        "(set assume_transaction = false only for runners that really do not wrap; disable the wrapper per migration otherwise).",
        docs=(DOC_CREATE_INDEX, DOC_DROP_INDEX, DOC_REINDEX),
    ),
    Rule(
        "ML003", "drop-index-not-concurrent", WARNING, "ACCESS EXCLUSIVE on the table",
        "DROP INDEX without CONCURRENTLY.",
        "A normal DROP INDEX takes ACCESS EXCLUSIVE on the table, which blocks reads too while it waits for and holds the lock.",
        "DROP INDEX CONCURRENTLY IF EXISTS idx;  -- outside any transaction block",
        size_sensitive=True, docs=(DOC_DROP_INDEX,),
    ),
    Rule(
        "ML004", "alter-column-type", WARNING, "ACCESS EXCLUSIVE; table and indexes are normally rewritten",
        "ALTER COLUMN ... TYPE on an existing table.",
        "Changing a column type normally rewrites the table and its indexes under ACCESS EXCLUSIVE. Exceptions exist (binary-coercible changes such as varchar to text with no USING), but the linter cannot see the old type.",
        "1. ADD COLUMN new_col with the new type\n2. write to both columns from the app (or a trigger)\n"
        "3. backfill in batches outside the migration\n4. switch reads, then drop the old column in a later release",
        size_sensitive=True, docs=(DOC_ALTER,),
    ),
    Rule(
        "ML005", "set-not-null-without-check", WARNING, "ACCESS EXCLUSIVE plus a full table scan",
        "SET NOT NULL with no validated CHECK (col IS NOT NULL) seen earlier.",
        "SET NOT NULL scans the whole table while holding ACCESS EXCLUSIVE. From PostgreSQL 12 the scan is skipped when a valid CHECK constraint already proves the column has no NULLs.",
        "ALTER TABLE t ADD CONSTRAINT t_col_nn CHECK (col IS NOT NULL) NOT VALID;\n"
        "ALTER TABLE t VALIDATE CONSTRAINT t_col_nn;   -- SHARE UPDATE EXCLUSIVE, writes keep going\n"
        "ALTER TABLE t ALTER COLUMN col SET NOT NULL;  -- PG 12+: no scan\n"
        "ALTER TABLE t DROP CONSTRAINT t_col_nn;\n"
        "-- PG 18+: ADD CONSTRAINT t_col_nn NOT NULL col NOT VALID; then VALIDATE CONSTRAINT",
        size_sensitive=True, docs=(DOC_ALTER,),
    ),
    Rule(
        "ML006", "foreign-key-without-not-valid", WARNING, "SHARE ROW EXCLUSIVE on both the table and the referenced table",
        "ADD FOREIGN KEY without NOT VALID on an existing table.",
        "Adding a foreign key checks every existing row while holding SHARE ROW EXCLUSIVE on both tables, which blocks writes to both.",
        "ALTER TABLE t ADD CONSTRAINT t_fk FOREIGN KEY (x) REFERENCES p (id) NOT VALID;\n"
        "ALTER TABLE t VALIDATE CONSTRAINT t_fk;  -- SHARE UPDATE EXCLUSIVE on t, ROW SHARE on p",
        size_sensitive=True, docs=(DOC_ALTER,),
    ),
    Rule(
        "ML007", "check-without-not-valid", WARNING, "ACCESS EXCLUSIVE plus a full table scan",
        "ADD CHECK (or table-level NOT NULL) constraint without NOT VALID on an existing table.",
        "Most ADD CONSTRAINT forms take ACCESS EXCLUSIVE, and without NOT VALID the table is scanned to check existing rows while the lock is held.",
        "ALTER TABLE t ADD CONSTRAINT t_chk CHECK (...) NOT VALID;\nALTER TABLE t VALIDATE CONSTRAINT t_chk;",
        size_sensitive=True, docs=(DOC_ALTER,),
    ),
    Rule(
        "ML008", "add-column-rewrite", ERROR, "ACCESS EXCLUSIVE for a full table and index rewrite",
        "ADD COLUMN whose default forces a rewrite: volatile default, serial, identity, stored generated column, or any non-null default before PostgreSQL 11.",
        "A volatile default (clock_timestamp(), random(), gen_random_uuid(), nextval()), an identity column or a stored generated column rewrites the entire table and its indexes. Before PostgreSQL 11 any non-null default did.",
        "1. ADD COLUMN col type;  (no default, or a constant default on PG 11+)\n"
        "2. ALTER COLUMN col SET DEFAULT <volatile expr>;  -- applies to new rows only\n"
        "3. backfill existing rows in batches outside the migration",
        size_sensitive=True, docs=(DOC_ALTER, DOC_PG11),
    ),
    Rule(
        "ML009", "add-column-not-null-without-default", ERROR, "ACCESS EXCLUSIVE",
        "ADD COLUMN ... NOT NULL with no DEFAULT on an existing table.",
        "Existing rows would get NULL, so the statement fails on any non-empty table.",
        "ADD COLUMN col type DEFAULT <constant> NOT NULL (PG 11+, no rewrite),\nor add it nullable, backfill, then use the ML005 pattern.",
        docs=(DOC_ALTER,),
    ),
    Rule(
        "ML010", "rename-breaks-running-code", WARNING, "ACCESS EXCLUSIVE (brief)",
        "RENAME of a column or table.",
        "The lock is short, but application servers still running the old release query the old name and fail until every instance is deployed.",
        "Expand/contract: add the new column (or a view with the new name), write to both, move readers,\nthen remove the old name in a later release.",
        docs=(DOC_ALTER,),
    ),
    Rule(
        "ML011", "drop-column-breaks-running-code", WARNING, "ACCESS EXCLUSIVE (brief)",
        "DROP COLUMN.",
        "Code from the previous release may still select or insert the column. ORMs that list every column fail on the next query.",
        "Release 1: stop reading and writing the column (ignore it in the ORM).\nRelease 2: DROP COLUMN.",
        docs=(DOC_ALTER,),
    ),
    Rule(
        "ML012", "drop-table", ERROR, "ACCESS EXCLUSIVE",
        "DROP TABLE on a table not created in the same file.",
        "Destructive and not reversible by a down migration; running code that still reads the table fails.",
        "Stop all reads and writes first, rename it aside (or revoke access) for a release, keep a backup, then drop.",
        docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML013", "truncate", ERROR, "ACCESS EXCLUSIVE",
        "TRUNCATE in a migration.",
        "Removes every row at once under ACCESS EXCLUSIVE. Data migrations rarely mean to do this on a live table.",
        "Delete in batches by key outside the migration, or move the data with a reviewed one-off job.",
        docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML014", "missing-lock-timeout", WARNING, "n/a (session setting)",
        "A statement that blocks writes runs with no lock_timeout (or one above the configured max).",
        "If the lock is not granted at once, the DDL waits in the lock queue and every later query on the table queues behind it. lock_timeout makes it give up instead.",
        "SET lock_timeout = '2s';  -- before the risky statement, then retry the migration on failure",
        docs=(DOC_CLIENT,),
    ),
    Rule(
        "ML015", "ddl-and-backfill-in-one-transaction", WARNING, "the DDL lock is held until COMMIT",
        "A transaction block mixes lock-taking DDL with UPDATE/DELETE.",
        "Locks are kept until the transaction ends, so the table stays locked for the whole backfill.",
        "Commit the DDL in its own short transaction; run the backfill afterwards in batches.",
        docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML016", "unbatched-backfill", WARNING, "ROW EXCLUSIVE plus a row lock on every touched row",
        "UPDATE or DELETE without WHERE in a migration.",
        "One statement touches every row: long-held row locks, a large WAL burst and table bloat.",
        "UPDATE t SET ... WHERE id BETWEEN :lo AND :hi;  -- loop in batches from a script, committing each",
        size_sensitive=True, docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML017", "combinable-alters", INFO, "ACCESS EXCLUSIVE per statement",
        "Several ALTER TABLE statements on the same table that could be one.",
        "Each statement takes its own ACCESS EXCLUSIVE lock and, if it rewrites or scans, its own pass over the table. ALTER TABLE accepts a list of subcommands applied in one pass.",
        "ALTER TABLE t ADD COLUMN a int, ADD COLUMN b text, ALTER COLUMN c SET DEFAULT 0;",
        docs=(DOC_ALTER,),
    ),
    Rule(
        "ML018", "table-rewrite-command", ERROR, "ACCESS EXCLUSIVE",
        "VACUUM FULL or CLUSTER in a migration.",
        "Both rewrite the whole table under ACCESS EXCLUSIVE, blocking reads and writes for the duration.",
        "Run maintenance separately in a window, or use an online repacking tool.",
        size_sensitive=True, docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML019", "reindex-not-concurrent", WARNING, "blocks writes on the table, ACCESS EXCLUSIVE on the index",
        "REINDEX without CONCURRENTLY.",
        "Plain REINDEX locks out writes on the parent table and takes ACCESS EXCLUSIVE on the index, which blocks queries that would use it.",
        "REINDEX INDEX CONCURRENTLY idx;  -- outside any transaction block",
        size_sensitive=True, docs=(DOC_REINDEX,),
    ),
    Rule(
        "ML020", "explicit-lock-table", WARNING, "the mode named (ACCESS EXCLUSIVE if none)",
        "LOCK TABLE in a mode that blocks writes.",
        "LOCK TABLE with no mode takes ACCESS EXCLUSIVE, which blocks every query on the table until commit.",
        "Drop the explicit lock, or take the weakest mode that works and keep the transaction short with lock_timeout set.",
        docs=(DOC_LOCKING,),
    ),
    Rule(
        "ML021", "add-unique-or-pk-builds-index", WARNING, "ACCESS EXCLUSIVE while the index builds",
        "ADD UNIQUE / PRIMARY KEY constraint without USING INDEX on an existing table.",
        "The constraint builds its index while holding the ALTER TABLE lock.",
        "CREATE UNIQUE INDEX CONCURRENTLY t_x_key ON t (x);\nALTER TABLE t ADD CONSTRAINT t_x_key UNIQUE USING INDEX t_x_key;",
        size_sensitive=True, docs=(DOC_ALTER, DOC_CREATE_INDEX),
    ),
    Rule(
        "ML022", "concurrent-build-under-statement-timeout", INFO, "SHARE UPDATE EXCLUSIVE",
        "CREATE INDEX / REINDEX CONCURRENTLY while a statement_timeout is in effect.",
        "If the timeout cancels a concurrent build it leaves an INVALID index that still costs write overhead.",
        "SET statement_timeout = 0;  -- for this statement only, keep lock_timeout set\n-- after a failure: DROP INDEX CONCURRENTLY the invalid index and retry",
        docs=(DOC_CREATE_INDEX, DOC_CLIENT),
    ),
    Rule(
        "ML900", "unterminated-literal", ERROR, "n/a",
        "A string, quoted identifier, dollar quote or block comment is never closed.",
        "Everything after it was read as one token, so statements after this point were not checked.",
        "Close the literal. Check for a missing $tag$ or an unescaped quote.",
    ),
]

RULES: dict[str, Rule] = {r.id: r for r in _RULES}

VOLATILE_FUNCTIONS = frozenset({
    "random", "clock_timestamp", "timeofday", "gen_random_uuid", "uuid_generate_v1",
    "uuid_generate_v1mc", "uuid_generate_v4", "nextval", "setseed",
})
SERIAL_TYPES = frozenset({"serial", "serial4", "bigserial", "serial8", "smallserial", "serial2"})
WRITE_BLOCKING = frozenset({"SHARE", "SHARE ROW EXCLUSIVE", "EXCLUSIVE", "ACCESS EXCLUSIVE"})
