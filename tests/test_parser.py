from migrate_lint.parser import parse, timeout_ms
from migrate_lint.splitter import split_sql


def p(sql):
    return parse(split_sql(sql).statements[0])


def test_create_index_variants():
    x = p("CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS books_isbn_key ON ONLY public.books (isbn)")
    assert (x.kind, x.table, x.index_name, x.concurrently) == ("create_index", "public.books", "books_isbn_key", True)
    y = p("create index on Orders (placed_at)")
    assert (y.table, y.index_name, y.concurrently) == ("orders", None, False)


def test_quoted_names_keep_case():
    x = p('ALTER TABLE "Public"."Books" ADD COLUMN "Title" text')
    assert x.table == "Public.Books"
    assert x.actions[0].column == "Title"


def test_alter_multiple_actions():
    x = p("ALTER TABLE books ADD COLUMN a int DEFAULT 0, ALTER COLUMN b TYPE bigint USING b::bigint, DROP COLUMN IF EXISTS c")
    kinds = [a.kind for a in x.actions]
    assert kinds == ["add_column", "alter_type", "drop_column"]
    assert x.actions[0].detail["default"] == "0"
    assert x.actions[1].detail["using"] == "b::bigint"
    assert x.actions[2].column == "c"


def test_add_column_details():
    a = p("ALTER TABLE t ADD COLUMN IF NOT EXISTS c numeric(10, 2) NOT NULL DEFAULT 1.5").actions[0]
    assert a.detail["not_null"] and a.detail["default"] == "1.5"
    assert a.detail["type"].startswith("numeric")
    b = p("ALTER TABLE t ADD c bigint GENERATED ALWAYS AS IDENTITY").actions[0]
    assert b.detail["identity"]
    s = p("ALTER TABLE t ADD c int GENERATED ALWAYS AS (a + 1) STORED").actions[0]
    assert s.detail["generated_stored"] is True


def test_constraints():
    fk = p("ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (book_id) REFERENCES public.books (id) NOT VALID").actions[0]
    assert fk.detail["type"] == "FOREIGN KEY" and fk.detail["not_valid"] and fk.detail["ref_table"] == "public.books"
    chk = p("ALTER TABLE t ADD CHECK (price > 0)").actions[0]
    assert chk.detail["type"] == "CHECK" and not chk.detail["not_valid"] and chk.name is None
    uq = p("ALTER TABLE t ADD CONSTRAINT k UNIQUE USING INDEX k").actions[0]
    assert uq.detail["using_index"]
    nn = p("ALTER TABLE t ADD CONSTRAINT nn NOT NULL c NOT VALID").actions[0]
    assert nn.detail["type"] == "NOT NULL" and nn.detail["not_valid"]


def test_renames():
    assert p("ALTER TABLE t RENAME COLUMN a TO b").actions[0].kind == "rename_column"
    assert p("ALTER TABLE t RENAME a TO b").actions[0].kind == "rename_column"
    assert p("ALTER TABLE t RENAME TO u").actions[0].name == "u"
    assert p("ALTER TABLE t RENAME CONSTRAINT x TO y").actions[0].kind == "rename_constraint"


def test_where_detection_ignores_subqueries():
    assert not p("UPDATE t SET a = (SELECT 1 FROM u WHERE u.id = 1)").has_where
    assert p("UPDATE t SET a = 1 WHERE id < 10").has_where
    assert not p("DELETE FROM ONLY t").has_where


def test_lock_and_set():
    lk = p("LOCK TABLE a, b IN SHARE ROW EXCLUSIVE MODE")
    assert lk.tables == ["a", "b"] and lk.lock_mode == "SHARE ROW EXCLUSIVE"
    assert p("LOCK books").lock_mode == "ACCESS EXCLUSIVE"
    s = p("SET LOCAL lock_timeout TO '3s'")
    assert (s.setting, s.value, s.is_local) == ("lock_timeout", "3s", True)
    sc = p("SELECT set_config('lock_timeout', '4s', false)")
    assert (sc.kind, sc.setting, sc.value) == ("set", "lock_timeout", "4s")


def test_maintenance():
    assert p("VACUUM (FULL, ANALYZE) books").full
    assert p("VACUUM FULL VERBOSE books").table == "books"
    r = p("REINDEX (VERBOSE) INDEX CONCURRENTLY books_idx")
    assert r.concurrently and r.index_name == "books_idx"
    assert p("CLUSTER VERBOSE books USING books_pkey").table == "books"
    t = p("TRUNCATE TABLE ONLY a, b CASCADE")
    assert t.tables == ["a", "b"]


def test_timeout_ms():
    assert timeout_ms("5s") == 5000
    assert timeout_ms("'250ms'") == 250
    assert timeout_ms("1min") == 60000
    assert timeout_ms("1500") == 1500
    assert timeout_ms("0") == 0
    assert timeout_ms("500us") == 0
    assert timeout_ms("nonsense") is None
