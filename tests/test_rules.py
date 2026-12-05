import pytest

from migrate_lint.analyzer import lint, lint_text
from migrate_lint.config import Config, ConfigError, from_dict
from migrate_lint.loader import MigrationFile
from migrate_lint.rules import RULES

LT = "SET lock_timeout = '2s';\n"


def rules_of(sql, cfg=None):
    return sorted({f.rule for f in lint_text(sql, cfg).active})


CASES = [
    ("ML001", LT + "CREATE INDEX i ON books (title);", "CREATE INDEX CONCURRENTLY i ON books (title);"),
    ("ML002", LT + "BEGIN; CREATE INDEX CONCURRENTLY i ON books (title); COMMIT;", "CREATE INDEX CONCURRENTLY i ON books (title);"),
    ("ML003", LT + "DROP INDEX books_title_idx;", "DROP INDEX CONCURRENTLY books_title_idx;"),
    ("ML004", LT + "ALTER TABLE orders ALTER COLUMN total TYPE bigint;", LT + "ALTER TABLE orders ADD COLUMN total_v2 bigint;"),
    ("ML005", LT + "ALTER TABLE books ALTER COLUMN isbn SET NOT NULL;",
     LT + "ALTER TABLE books ADD CONSTRAINT nn CHECK (isbn IS NOT NULL) NOT VALID;\nALTER TABLE books VALIDATE CONSTRAINT nn;\n"
     "ALTER TABLE books ALTER COLUMN isbn SET NOT NULL;"),
    ("ML006", LT + "ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (b) REFERENCES books (id);",
     LT + "ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (b) REFERENCES books (id) NOT VALID;\nALTER TABLE orders VALIDATE CONSTRAINT fk;"),
    ("ML007", LT + "ALTER TABLE books ADD CONSTRAINT c CHECK (price > 0);", LT + "ALTER TABLE books ADD CONSTRAINT c CHECK (price > 0) NOT VALID;"),
    ("ML008", LT + "ALTER TABLE books ADD COLUMN u uuid DEFAULT gen_random_uuid();", LT + "ALTER TABLE books ADD COLUMN u timestamptz DEFAULT now();"),
    ("ML009", LT + "ALTER TABLE books ADD COLUMN r text NOT NULL;", LT + "ALTER TABLE books ADD COLUMN r text NOT NULL DEFAULT 'x';"),
    ("ML010", LT + "ALTER TABLE books RENAME COLUMN title TO name;", LT + "ALTER TABLE books ADD COLUMN name text;"),
    ("ML011", LT + "ALTER TABLE books DROP COLUMN isbn;", LT + "ALTER TABLE books ALTER COLUMN isbn DROP NOT NULL;"),
    ("ML012", LT + "DROP TABLE books;", LT + "CREATE TABLE scratch (id int);\nDROP TABLE scratch;"),
    ("ML013", LT + "TRUNCATE books;", LT + "DELETE FROM books WHERE id < 10;"),
    ("ML014", "ALTER TABLE books ADD COLUMN n text;", LT + "ALTER TABLE books ADD COLUMN n text;"),
    ("ML015", LT + "BEGIN;\nALTER TABLE books ADD COLUMN f bool;\nUPDATE books SET f = true WHERE id < 9;\nCOMMIT;",
     LT + "ALTER TABLE books ADD COLUMN f bool;\nBEGIN;\nUPDATE books SET f = true WHERE id < 9;\nCOMMIT;"),
    ("ML016", LT + "UPDATE books SET price = 0;", LT + "UPDATE books SET price = 0 WHERE id BETWEEN 1 AND 100;"),
    ("ML017", LT + "ALTER TABLE books ADD COLUMN a int;\nALTER TABLE books ADD COLUMN b int;", LT + "ALTER TABLE books ADD COLUMN a int, ADD COLUMN b int;"),
    ("ML018", LT + "VACUUM FULL books;", LT + "VACUUM (ANALYZE) books;"),
    ("ML019", LT + "REINDEX TABLE books;", "REINDEX TABLE CONCURRENTLY books;"),
    ("ML020", LT + "BEGIN; LOCK TABLE books; COMMIT;", LT + "BEGIN; LOCK TABLE books IN ROW SHARE MODE; COMMIT;"),
    ("ML021", LT + "ALTER TABLE books ADD CONSTRAINT k UNIQUE (isbn);",
     LT + "CREATE UNIQUE INDEX CONCURRENTLY k ON books (isbn);\nALTER TABLE books ADD CONSTRAINT k UNIQUE USING INDEX k;"),
    ("ML022", "SET statement_timeout = '30s';\nCREATE INDEX CONCURRENTLY i ON books (a);", "SET statement_timeout = 0;\nCREATE INDEX CONCURRENTLY i ON books (a);"),
    ("ML900", "SELECT 'open;", "SELECT 'closed';"),
]


def test_every_rule_has_a_case():
    assert {c[0] for c in CASES} == set(RULES)


@pytest.mark.parametrize("rule,risky,safe", CASES, ids=[c[0] for c in CASES])
def test_rule_fires_exactly(rule, risky, safe):
    assert rules_of(risky) == [rule]
    assert rule not in rules_of(safe)
    assert rules_of(safe) == []


def test_rule_metadata_complete():
    for r in RULES.values():
        assert r.lock and r.why and r.safe and r.summary
        assert r.severity in ("error", "warning", "info")


def test_size_hints_move_severity():
    cfg = from_dict({"tables": {"orders": 5_000_000, "tags": 10}})
    big = lint_text(LT + "CREATE INDEX i ON public.orders (a);", cfg).active[0]
    small = lint_text(LT + "CREATE INDEX i ON tags (a);", cfg).active[0]
    unknown = lint_text(LT + "CREATE INDEX i ON other (a);", cfg).active[0]
    assert (big.severity, small.severity, unknown.severity) == ("error", "info", "warning")


def test_volatile_default_before_pg11():
    cfg = Config(postgres_version=10)
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN s int DEFAULT 0;", cfg) == ["ML008"]
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN s int DEFAULT 0;", Config(postgres_version=11)) == []
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN s int DEFAULT NULL;", cfg) == []


def test_set_not_null_check_skip_needs_pg12():
    sql = (LT + "ALTER TABLE books ADD CONSTRAINT nn CHECK (isbn IS NOT NULL) NOT VALID;\n"
           "ALTER TABLE books VALIDATE CONSTRAINT nn;\nALTER TABLE books ALTER COLUMN isbn SET NOT NULL;")
    assert rules_of(sql, Config(postgres_version=11)) == ["ML005"]
    assert rules_of(sql, Config(postgres_version=12)) == []


def test_unvalidated_check_does_not_count():
    sql = LT + "ALTER TABLE books ADD CONSTRAINT nn CHECK (isbn IS NOT NULL) NOT VALID;\nALTER TABLE books ALTER COLUMN isbn SET NOT NULL;"
    assert rules_of(sql) == ["ML005"]


def test_validated_check_carries_across_files():
    files = [
        MigrationFile(None, "1.sql", "numbered", LT + "ALTER TABLE books ADD CONSTRAINT nn CHECK (isbn IS NOT NULL) NOT VALID;\nALTER TABLE books VALIDATE CONSTRAINT nn;"),
        MigrationFile(None, "2.sql", "numbered", LT + "ALTER TABLE books ALTER COLUMN isbn SET NOT NULL;"),
    ]
    assert lint(files).active == []


def test_new_table_only_within_same_file():
    files = [
        MigrationFile(None, "1.sql", "numbered", "CREATE TABLE gifts (id int);\nCREATE INDEX gifts_i ON gifts (id);"),
        MigrationFile(None, "2.sql", "numbered", LT + "CREATE INDEX gifts_j ON gifts (id);"),
    ]
    got = [(f.path, f.rule) for f in lint(files).active]
    assert got == [("2.sql", "ML001")]


def test_assume_transaction():
    cfg = Config(assume_transaction=True)
    assert rules_of("CREATE INDEX CONCURRENTLY i ON books (a);", cfg) == ["ML002"]
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN f bool;\nUPDATE books SET f = true WHERE id = 1;", cfg) == ["ML015"]


def test_lock_timeout_scope():
    sql = "BEGIN;\nSET LOCAL lock_timeout = '1s';\nALTER TABLE books ADD COLUMN a int;\nCOMMIT;\nALTER TABLE books ADD COLUMN b int;"
    found = [(f.rule, f.line) for f in lint_text(sql).active]
    assert ("ML014", 5) in found
    assert rules_of("SET lock_timeout = '1s';\nRESET lock_timeout;\nALTER TABLE books ADD COLUMN b int;") == ["ML014"]
    assert rules_of("SELECT set_config('lock_timeout', '1s', false);\nALTER TABLE books ADD COLUMN b int;") == []


def test_lock_timeout_max_and_runner_setting():
    cfg = from_dict({"timeouts": {"max_lock_timeout": "5s"}})
    assert rules_of("SET lock_timeout = '30s';\nALTER TABLE books ADD COLUMN a int;", cfg) == ["ML014"]
    runner = from_dict({"timeouts": {"lock_timeout": "2s"}})
    assert rules_of("ALTER TABLE books ADD COLUMN a int;", runner) == []
    off = from_dict({"timeouts": {"require_lock_timeout": False}})
    assert rules_of("ALTER TABLE books ADD COLUMN a int;", off) == []


def test_ml014_reported_once_per_file():
    sql = "ALTER TABLE a ADD COLUMN x int;\nALTER TABLE b ADD COLUMN y int;\nALTER TABLE c ADD COLUMN z int;"
    assert sum(f.rule == "ML014" for f in lint_text(sql).active) == 1


def test_inline_ignore_with_reason():
    sql = LT + "-- migrate-lint: ignore ML010 -- view keeps the old name\nALTER TABLE books RENAME COLUMN a TO b;"
    rep = lint_text(sql)
    assert rep.active == []
    assert rep.suppressed[0].suppressed == "view keeps the old name"
    assert rep.suppressed[0].suppressed_by == "inline"


def test_inline_ignore_file():
    sql = "-- migrate-lint: ignore-file ML014 reason: runner sets lock_timeout\nALTER TABLE a ADD COLUMN x int;\nALTER TABLE b ADD COLUMN y int;"
    rep = lint_text(sql)
    assert rep.active == [] and len(rep.suppressed) == 1


def test_config_ignore_by_path_and_table():
    cfg = from_dict({"ignore": [{"rule": "ML011", "path": "db/*.sql", "table": "books", "reason": "unused column"}]})
    rep = lint([MigrationFile(None, "db/9.sql", "numbered", LT + "ALTER TABLE books DROP COLUMN a;\nALTER TABLE orders DROP COLUMN b;")], cfg)
    assert [f.table for f in rep.active] == ["orders"]
    assert rep.suppressed[0].suppressed_by == "config"


def test_config_ignore_requires_reason():
    with pytest.raises(ConfigError):
        from_dict({"ignore": [{"rule": "ML011"}]})
    with pytest.raises(ConfigError):
        from_dict({"bogus": 1})
    with pytest.raises(ConfigError):
        from_dict({"tables": {"t": -1}})


def test_volatile_functions_extended_by_config():
    cfg = from_dict({"volatile_functions": ["make_slug"]})
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN s text DEFAULT make_slug();", cfg) == ["ML008"]


def test_serial_and_stored_generated_rewrite():
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN n bigserial;") == ["ML008"]
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN n int GENERATED ALWAYS AS (price * 2) STORED;") == ["ML008"]
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN n int GENERATED ALWAYS AS (price * 2) VIRTUAL;") == []
    assert rules_of(LT + "ALTER TABLE books ADD COLUMN n int GENERATED ALWAYS AS (price * 2);") == []


def test_ddl_inside_function_body_is_ignored():
    sql = LT + "CREATE FUNCTION f() RETURNS void AS $$ BEGIN DROP TABLE books; END $$ LANGUAGE plpgsql;"
    assert rules_of(sql) == []


def test_drop_index_of_index_created_in_same_file():
    assert rules_of(LT + "CREATE INDEX CONCURRENTLY i ON books (a);\nDROP INDEX i;") == []


def test_fk_only_alter_takes_share_row_exclusive():
    rep = lint_text("ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (b) REFERENCES books (id) NOT VALID;")
    assert "SHARE ROW EXCLUSIVE" in rep.active[0].message
