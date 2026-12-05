# migrate-lint

Offline safety linter for PostgreSQL migration files. It reads `.sql` migrations, splits them into statements with its own tokenizer, and flags the statements that take heavy locks, rewrite tables, fail inside transactions, or break application code that is still running. Each finding names the lock the statement takes and the multi-step pattern that avoids it.

It never connects to a database. It runs on the Python standard library only (3.11+).

Unrelated to similarly named tools on PyPI or GitHub (for example the `migration-lint` package). The distribution name `migrate-lint` was not taken on PyPI when checked on 2026-12-05.

![Overview of the HTML report](docs/overview.png)

## Quickstart

```bash
pip install -e .            # or: pip install -e ".[dev]" for tests and ruff
migrate-lint check db/migrations
migrate-lint check db/migrations -c migrate-lint.toml -f sarif -o migrate-lint.sarif
migrate-lint check db/migrations -f markdown > pr-comment.md
migrate-lint check db/migrations -f html -o report.html
migrate-lint rules -v       # rule catalog with locks and safe patterns
migrate-lint split db/migrations/0042_add_index.sql   # debug view of the splitter
migrate-lint eval           # synthetic precision/recall + splitter torture tests
```

Try it on the bundled synthetic bookshop migrations:

```bash
migrate-lint check examples/bookshop/migrations -c examples/bookshop/migrate-lint.toml --show-suppressed
migrate-lint check examples/bookshop/fixed -c examples/bookshop/migrate-lint.toml --fail-on info
```

The first run reports 7 errors, 2 warnings, 1 info and 2 suppressed findings. The second (the same changes rewritten with safe patterns) reports nothing.

### Exit codes

| Code | Meaning |
|---:|---|
| 0 | no active finding at or above `--fail-on` (default `error`; `never` always exits 0) |
| 1 | at least one active finding at or above `--fail-on` |
| 2 | usage, config or file error |

### Output formats

`-f text` (default), `json`, `sarif` (SARIF 2.1.0 with rule metadata, start and end line and column, and `suppressions` for ignored findings), `markdown` (a PR comment with a findings table and folded safe patterns), `html` (a self-contained report: no external URLs or fonts, light and dark themes, frosted glass look).

## Input layouts

`check` takes files and directories. Directories are searched recursively for `.sql` and put in apply order:

- plain numbered files: `0001_create_books.sql`, `20240105120000_add_index.sql` (natural number order)
- Flyway: `V1__init.sql`, `V1_1__more.sql`, `V10__later.sql`; repeatable `R__*.sql` last; undo `U*.sql` skipped
- one folder per migration (Rails/Django/Prisma style when the SQL is available): `20240105_add_index/up.sql` or `migration.sql`
- `down.sql`, `*.down.sql`, `rollback.sql` and `revert.sql` are skipped unless `include_down = true`

Files may be UTF-8 (with or without BOM) or UTF-16 with a BOM, with LF, CRLF or CR line endings. Paths are printed with forward slashes on every OS.

## The splitter

The splitter is written for this tool and handles:

- single-quoted strings with `''` escapes, where a backslash is an ordinary character
- `E'...'` escape strings with backslash escapes, and `U&'...'` / `U&"..."`
- double-quoted identifiers with `""` escapes
- dollar quotes `$$ ... $$` and tagged `$fn$ ... $fn$`, including nested different tags; `$1` parameters and identifiers containing `$` are not mistaken for quotes
- `--` line comments and nested `/* /* */ */` block comments
- semicolons inside function bodies, including SQL-standard `BEGIN ATOMIC ... END` bodies (with `CASE ... END` inside)
- psql meta-commands (`\set`, `\echo`, `\gexec` ...): skipped with a note; a meta-command after a query ends that statement, as in psql
- `BEGIN` / `START TRANSACTION` / `COMMIT` / `END` / `ROLLBACK` / `ABORT` blocks (`ROLLBACK TO SAVEPOINT` keeps the block open), with notes for a nested `BEGIN` or a block that is never committed
- unterminated strings, quotes or comments: reported as ML900, because nothing after them was checked

## Configuration

`--config FILE`, otherwise `./migrate-lint.toml`, otherwise `[tool.migrate-lint]` in `./pyproject.toml`. All keys are optional; unknown keys are an error.

```toml
postgres_version = 16          # default 14; changes ML008 (before 11) and ML005 (before 12)
large_table_rows = 1_000_000   # rows at or above this count as large

[tables]                       # size hints; nothing is measured
orders = 12_000_000
"public.customers" = { rows = 2_300_000 }
tags = 40

[timeouts]
require_lock_timeout = true    # ML014 on
max_lock_timeout = "5s"        # ML014 also fires when lock_timeout is set higher than this
# lock_timeout = "2s"          # the runner already sets this per session
# statement_timeout = "30s"    # the runner already sets this (feeds ML022)

[migrations]
assume_transaction = false     # true when the runner wraps each file in BEGIN/COMMIT
include_down = false

volatile_functions = ["make_slug"]   # extra functions to treat as volatile in defaults

[[ignore]]
rule = "ML010"
path = "*/0006_cleanup.sql"    # optional glob on the displayed path
table = "shipments"            # optional
reason = "read through a view that exposes both names"   # required
```

Size-sensitive rules (marked below) move with the hints: a configured large table makes the finding an error, a configured small table makes it info, an unknown table keeps the default severity.

Inline suppressions go in a comment before the statement; the reason is kept in every output format:

```sql
-- migrate-lint: ignore ML011 -- column unused since release 41
ALTER TABLE customers DROP COLUMN fax_number;
-- migrate-lint: ignore-file ML014 -- runner sets lock_timeout
```

A table or index created earlier in the same file counts as new and empty, so plain `CREATE INDEX`, constraints and renames on it are not flagged. A table created in an earlier file is treated as existing, since that file has probably been applied long ago. Validated `CHECK (col IS NOT NULL)` constraints carry across files.

## Rule catalog

Lock modes are summarized from the PostgreSQL documentation pages listed under Sources, which I read for this project (current docs, version 19, plus the version 11, 12, 17 and 18 ALTER TABLE pages and the 11.0 release notes where a rule depends on the server version). "Size" marks size-sensitive rules.

| Id | Name | Default | Size | Lock taken | Flags |
|---|---|---|:-:|---|---|
| ML001 | create-index-not-concurrent | warning | yes | SHARE on the table (blocks writes, allows reads) | CREATE INDEX without CONCURRENTLY on an existing table |
| ML002 | concurrently-in-transaction | error | | n/a, the statement fails | CREATE INDEX / DROP INDEX / REINDEX CONCURRENTLY inside a transaction block (or any file when `assume_transaction`) |
| ML003 | drop-index-not-concurrent | warning | yes | ACCESS EXCLUSIVE on the table | DROP INDEX without CONCURRENTLY |
| ML004 | alter-column-type | warning | yes | ACCESS EXCLUSIVE, table and indexes normally rewritten | ALTER COLUMN ... TYPE |
| ML005 | set-not-null-without-check | warning | yes | ACCESS EXCLUSIVE plus a full scan | SET NOT NULL with no validated `CHECK (col IS NOT NULL)` seen first (on PG 11 and older it fires even then) |
| ML006 | foreign-key-without-not-valid | warning | yes | SHARE ROW EXCLUSIVE on both tables | ADD FOREIGN KEY without NOT VALID |
| ML007 | check-without-not-valid | warning | yes | ACCESS EXCLUSIVE plus a full scan | ADD CHECK or table-level NOT NULL constraint without NOT VALID |
| ML008 | add-column-rewrite | error | yes | ACCESS EXCLUSIVE, full table and index rewrite | ADD COLUMN with a volatile default, serial, identity or stored generated column; any non-null default before PG 11 |
| ML009 | add-column-not-null-without-default | error | | ACCESS EXCLUSIVE | ADD COLUMN ... NOT NULL with no default (fails on a non-empty table) |
| ML010 | rename-breaks-running-code | warning | | ACCESS EXCLUSIVE (brief) | RENAME COLUMN / RENAME TO |
| ML011 | drop-column-breaks-running-code | warning | | ACCESS EXCLUSIVE (brief) | DROP COLUMN |
| ML012 | drop-table | error | | ACCESS EXCLUSIVE | DROP TABLE on a table not created in the same file |
| ML013 | truncate | error | | ACCESS EXCLUSIVE | TRUNCATE |
| ML014 | missing-lock-timeout | warning | | n/a (session setting) | a write-blocking lock requested with no lock_timeout, or one above `max_lock_timeout`; once per file |
| ML015 | ddl-and-backfill-in-one-transaction | warning | | DDL lock held until COMMIT | a transaction block with write-blocking DDL and an UPDATE/DELETE |
| ML016 | unbatched-backfill | warning | yes | ROW EXCLUSIVE plus a row lock per touched row | UPDATE or DELETE without a top-level WHERE |
| ML017 | combinable-alters | info | | ACCESS EXCLUSIVE per statement | several ALTER TABLE statements on one table that could be one list |
| ML018 | table-rewrite-command | error | yes | ACCESS EXCLUSIVE | VACUUM FULL, CLUSTER |
| ML019 | reindex-not-concurrent | warning | yes | blocks writes on the table, ACCESS EXCLUSIVE on the index | REINDEX without CONCURRENTLY |
| ML020 | explicit-lock-table | warning | | the mode named (ACCESS EXCLUSIVE if none) | LOCK TABLE in SHARE mode or stronger |
| ML021 | add-unique-or-pk-builds-index | warning | yes | ACCESS EXCLUSIVE while the index builds | ADD UNIQUE / PRIMARY KEY without USING INDEX |
| ML022 | concurrent-build-under-statement-timeout | info | | SHARE UPDATE EXCLUSIVE | a concurrent index build or reindex while statement_timeout is non-zero (a cancelled build leaves an INVALID index) |
| ML900 | unterminated-literal | error | | n/a | a string, quoted identifier, dollar quote or block comment that never closes |

### Safe patterns

| Problem | Safe pattern |
|---|---|
| ML001 / ML003 / ML019 | `CREATE INDEX CONCURRENTLY`, `DROP INDEX CONCURRENTLY`, `REINDEX ... CONCURRENTLY`, each in its own migration outside a transaction block. A failed concurrent build leaves an INVALID index: drop it concurrently and retry. |
| ML002 | Move the statement to a migration that the runner does not wrap in a transaction. |
| ML004 | Expand/contract: add a new column with the new type, write to both, backfill in batches outside the migration, switch reads, drop the old column in a later release. |
| ML005 | `ADD CONSTRAINT c CHECK (col IS NOT NULL) NOT VALID;` then `VALIDATE CONSTRAINT c;` (SHARE UPDATE EXCLUSIVE, writes continue) then `SET NOT NULL` (PG 12+ skips the scan) then drop the check. On PG 18+, `ADD CONSTRAINT c NOT NULL col NOT VALID;` then `VALIDATE CONSTRAINT c;`. |
| ML006 / ML007 | Add the constraint `NOT VALID`, then `VALIDATE CONSTRAINT` in a later statement or migration. |
| ML008 | Add the column with no default (or a constant default on PG 11+), `SET DEFAULT` the volatile expression for new rows, backfill old rows in batches. |
| ML009 | `ADD COLUMN c text NOT NULL DEFAULT 'x'` on PG 11+, or add it nullable, backfill, then the ML005 pattern. |
| ML010 / ML011 / ML012 | Expand/contract across releases: stop reading and writing the old name first, remove it in a later release. |
| ML013 / ML016 | Batched deletes or updates by key range from a script that commits each batch, outside the migration. |
| ML014 | `SET lock_timeout = '2s';` before risky DDL, and retry on timeout. |
| ML015 | Commit the DDL in a short transaction of its own; run the backfill afterwards. |
| ML017 | `ALTER TABLE t ADD COLUMN a int, ADD COLUMN b text;` (one lock, one pass). |
| ML018 | Run maintenance outside migrations, in a window. |
| ML020 | Drop the explicit lock, or take the weakest mode that works with lock_timeout set. |
| ML021 | `CREATE UNIQUE INDEX CONCURRENTLY k ON t (x);` then `ALTER TABLE t ADD CONSTRAINT k UNIQUE USING INDEX k;` |
| ML022 | `SET statement_timeout = 0;` for the concurrent build only, keeping lock_timeout. |

## Evaluation

`migrate-lint eval` generates a synthetic corpus for a fictional bookshop schema (books, authors, orders, customers, reviews, shipments and so on), lints every case on its own, and scores each rule. Per rule there are 12 risky cases with one planted problem and 12 safe cases written with the matching safe pattern. A third of each are "hard": quoted and schema-qualified names, comments containing semicolons between keywords, `ALTER TABLE IF EXISTS ONLY`, and the risky subcommand placed second in a list. On top of that come decoys (the risky SQL only inside a comment or a string literal), new-table cases (the risky statement on a table created earlier in the same file, where it is harmless), and four hidden cases (the DDL run through `EXECUTE` inside a `DO` block).

Results with the default seed 7 (`migrate-lint eval -f markdown`): 634 cases, 280 risky and 354 safe.

| Rule | TP | FP | FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| ML001 | 12 | 0 | 1 | 1.000 | 0.923 |
| ML002 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML003 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML004 | 12 | 0 | 1 | 1.000 | 0.923 |
| ML005 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML006 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML007 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML008 | 12 | 0 | 1 | 1.000 | 0.923 |
| ML009 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML010 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML011 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML012 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML013 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML014 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML015 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML016 | 12 | 0 | 1 | 1.000 | 0.923 |
| ML017 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML018 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML019 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML020 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML021 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML022 | 12 | 0 | 0 | 1.000 | 1.000 |
| ML900 | 12 | 0 | 0 | 1.000 | 1.000 |
| **all (micro)** | 276 | 0 | 4 | 1.000 | 0.986 |

| Case group | Cases | Exactly right |
|---|---:|---:|
| risky/plain | 184 | 184 |
| risky/hard | 92 | 92 |
| risky/hidden (DDL inside `DO ... EXECUTE`) | 4 | 0 |
| safe/plain | 184 | 184 |
| safe/hard | 92 | 92 |
| safe/decoy | 46 | 46 |
| safe/new-table | 32 | 32 |

A larger run (`--seed 2026 --per-rule 30`, 1,462 cases) gave 690 TP, 0 FP, 4 FN; the four misses are again the hidden `DO` block cases.

Splitter torture tests: 26 of 26 pass (quotes, `E''`, `U&''`, dollar tags, nested comments, psql meta-commands, CRLF and BOM, `BEGIN ATOMIC`, transaction tracking, a missing final semicolon). The list is in `src/migrate_lint/eval/harness.py`.

**Read these numbers with care.** One author wrote the corpus generator and the rules, from the same reading of the docs, so the corpus tests consistency with that reading rather than accuracy on real migrations. The perfect precision means the safe cases look like what the rules expect, nothing more. The eval did catch one real bug during development (ML017 missed alters when the same table was written as `books` in one statement and `public.books` in the next), which is now fixed and covered. The four planted misses show a real blind spot: dynamic SQL is not inspected.

## Limits

- Not a SQL parser for the full PostgreSQL grammar. It classifies the statement shapes the rules need; anything else is "other" and not checked.
- No knowledge of actual table sizes, row counts, existing indexes, column types or constraints unless you put size hints in the config. It cannot tell a binary-coercible type change (for example varchar to text) from a rewriting one, so ML004 fires on both.
- No runtime checks: it does not see lock queues, long-running transactions, replication lag or how long a statement really takes.
- DDL inside `DO` blocks, functions, `EXECUTE` strings or application code is not inspected.
- The volatile function list for ML008 is built in (`random`, `clock_timestamp`, `timeofday`, `gen_random_uuid`, `uuid_generate_v1`, `uuid_generate_v1mc`, `uuid_generate_v4`, `nextval`, `setseed`) plus anything in `volatile_functions`. Only `clock_timestamp()` is named as an example in the docs I read; the rest is my own list. Domain types with constraints also force a rewrite per the docs, but domains are not detected.
- ML014 treats every file as its own session. If your runner shares one session across files, or sets lock_timeout itself, say so with `[timeouts] lock_timeout`.
- ML008 flags `GENERATED ALWAYS AS (...) STORED` only. Per the CREATE TABLE docs, PostgreSQL 18 makes VIRTUAL the default (a virtual column never rewrites, per ALTER TABLE), and version 17 requires the `STORED` keyword, so a generated column with neither keyword is not flagged.
- `REINDEX` lock details differ slightly between the locking overview page (ACCESS EXCLUSIVE) and the REINDEX page (writes blocked on the table, ACCESS EXCLUSIVE on the index); the rule quotes the REINDEX page.

## Data

Every SQL file, example and eval case in this repository is synthetic: a made-up bookshop schema. No real schema or data was used.

## Sources

These are the pages I fetched and read for the lock modes and version notes:

- https://www.postgresql.org/docs/current/explicit-locking.html (table-level lock modes and which commands take them)
- https://www.postgresql.org/docs/current/sql-altertable.html (per-subcommand locks, NOT VALID, VALIDATE CONSTRAINT, rewrites, single-pass subcommand lists)
- https://www.postgresql.org/docs/11/sql-altertable.html (constant defaults without a rewrite; no CHECK-based skip for SET NOT NULL yet)
- https://www.postgresql.org/docs/12/sql-altertable.html (SET NOT NULL skips the scan when a valid CHECK proves no NULLs)
- https://www.postgresql.org/docs/17/sql-altertable.html (NOT VALID only for foreign key and CHECK)
- https://www.postgresql.org/docs/18/sql-altertable.html (NOT VALID also for not-null constraints)
- https://www.postgresql.org/docs/release/11.0/ (ADD COLUMN with a constant non-null default no longer rewrites)
- https://www.postgresql.org/docs/current/sql-createindex.html (CONCURRENTLY not allowed in a transaction block; INVALID index after a failed build)
- https://www.postgresql.org/docs/current/sql-dropindex.html (DROP INDEX locks; CONCURRENTLY not allowed in a transaction block)
- https://www.postgresql.org/docs/current/sql-reindex.html (REINDEX locks; CONCURRENTLY not allowed in a transaction block)
- https://www.postgresql.org/docs/current/runtime-config-client.html (lock_timeout and statement_timeout)
- https://www.postgresql.org/docs/17/sql-createtable.html and https://www.postgresql.org/docs/18/sql-createtable.html (STORED required in 17, VIRTUAL default in 18)

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest
```

CI runs ruff and pytest on Ubuntu and Windows with Python 3.11 and 3.14.

## Related projects

- [sql-lint-lab](https://github.com/chasebuilds/sql-lint-lab): SQL anti-pattern linter with its own tokenizer and parser
- [openapi-diff](https://github.com/chasebuilds/openapi-diff): OpenAPI breaking-change detector

## License

MIT, see [LICENSE](LICENSE).
