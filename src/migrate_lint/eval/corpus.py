"""Synthetic migration corpus for a fictional bookshop schema.

Every case is a small migration with the rule ids it is expected to trigger.
Risky cases plant one problem; safe cases use the multi-step equivalent.
A share of cases are "hard" (quoted names, schema prefixes, comments between
keywords, the risky subcommand second in a list) and a few are "hidden"
(DDL run through EXECUTE inside a DO block), which the linter cannot see.
The same person wrote this generator and the rules, so the numbers measure
consistency with the author's own reading of the docs, not field accuracy.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

TABLES = {
    "books": ["title", "isbn", "price_cents", "published_on", "author_id", "stock"],
    "authors": ["full_name", "country", "born_on", "bio"],
    "orders": ["customer_id", "status", "total_cents", "placed_at", "coupon_code"],
    "order_items": ["order_id", "book_id", "quantity", "unit_cents"],
    "customers": ["email", "display_name", "joined_at", "loyalty_points"],
    "reviews": ["book_id", "customer_id", "stars", "body"],
    "shipments": ["order_id", "carrier", "tracking_no", "shipped_at"],
    "inventory_moves": ["book_id", "delta", "reason", "moved_at"],
}
PARENTS = {"author_id": "authors", "customer_id": "customers", "order_id": "orders", "book_id": "books"}


@dataclass
class Case:
    id: str
    rule: str
    kind: str  # risky | safe
    variant: str  # plain | hard | hidden
    sql: str
    expected: frozenset[str]


class Gen:
    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)
        self.hard = False
        self.force: str | None = None

    def kw(self, s: str) -> str:
        if not self.hard:
            return s
        return self.r.choice([s, s.lower(), s.title()])

    def tbl(self, name: str) -> str:
        if not self.hard:
            return name
        return self.r.choice([f"public.{name}", f'"{name}"', f'public."{name}"', name])

    def col(self, name: str) -> str:
        return f'"{name}"' if self.hard and self.r.random() < 0.4 else name

    def sp(self) -> str:
        """Whitespace between tokens; hard cases get newlines and comments."""
        if not self.hard:
            return " "
        return self.r.choice([" ", "\n  ", " /* note; not a terminator */ ", "\n-- trailing; comment\n  ", "\t"])

    def pick(self) -> tuple[str, list[str]]:
        t = self.force or self.r.choice(sorted(TABLES))
        return t, TABLES[t]

    def lt(self) -> str:
        return f"SET lock_timeout = '{self.r.choice([1, 2, 3, 5])}s';\n"

    def stmt(self, *parts: str) -> str:
        return self.sp().join(parts) + ";\n"


def _do_block(sql: str) -> str:
    inner = sql.strip().rstrip(";").replace("'", "''")
    return f"DO $mig$\nBEGIN\n  EXECUTE '{inner}';\nEND\n$mig$;\n"


def _alter_prefix(g: Gen, table: str) -> str:
    if g.hard and g.r.random() < 0.5:
        return g.kw("ALTER TABLE IF EXISTS ONLY") + g.sp() + g.tbl(table)
    return g.kw("ALTER TABLE") + g.sp() + g.tbl(table)


def _lead_action(g: Gen, cols: list[str]) -> str:
    """A harmless first subcommand so the risky one is second in the list."""
    if g.hard and g.r.random() < 0.5:
        return g.kw("ALTER COLUMN") + " " + g.col(g.r.choice(cols)) + " " + g.kw("SET STATISTICS") + " 200," + g.sp()
    return ""


def risky(g: Gen, rule: str) -> tuple[str, set[str]]:
    t, cols = g.pick()
    c = g.r.choice(cols)
    idx = f"{t}_{c}_idx{g.r.randint(1, 99)}"
    a = _alter_prefix(g, t)
    lead = _lead_action(g, cols)
    if rule == "ML001":
        return g.lt() + g.stmt(g.kw("CREATE INDEX"), idx, g.kw("ON"), g.tbl(t), f"({g.col(c)})"), {"ML001"}
    if rule == "ML002":
        body = g.r.choice([
            g.stmt(g.kw("CREATE INDEX CONCURRENTLY"), idx, g.kw("ON"), g.tbl(t), f"({g.col(c)})"),
            g.stmt(g.kw("DROP INDEX CONCURRENTLY"), g.kw("IF EXISTS"), idx),
            g.stmt(g.kw("REINDEX INDEX CONCURRENTLY"), idx),
        ])
        return g.lt() + g.kw("BEGIN") + ";\n" + body + g.kw("COMMIT") + ";\n", {"ML002"}
    if rule == "ML003":
        return g.lt() + g.stmt(g.kw("DROP INDEX"), g.kw("IF EXISTS"), idx), {"ML003"}
    if rule == "ML004":
        typ = g.r.choice(["bigint", "numeric(12,2)", "varchar(200)", "timestamptz"])
        form = g.r.choice(["TYPE", "SET DATA TYPE"])
        using = g.r.choice(["", f" USING {c}::{typ}"])
        return g.lt() + g.stmt(a, lead + g.kw("ALTER COLUMN"), g.col(c), g.kw(form), typ + using), {"ML004"}
    if rule == "ML005":
        return g.lt() + g.stmt(a, lead + g.kw("ALTER COLUMN"), g.col(c), g.kw("SET NOT NULL")), {"ML005"}
    if rule == "ML006":
        fk = g.r.choice([k for k in PARENTS])
        parent = PARENTS[fk]
        return g.lt() + g.stmt(a, lead + g.kw("ADD CONSTRAINT"), f"{t}_{fk}_fk", g.kw("FOREIGN KEY"), f"({fk})", g.kw("REFERENCES"), g.tbl(parent), "(id)"), {"ML006"}
    if rule == "ML007":
        return g.lt() + g.stmt(a, lead + g.kw("ADD CONSTRAINT"), f"{t}_{c}_chk", g.kw("CHECK"), f"(length({g.col(c)}::text) < 500)"), {"ML007"}
    if rule == "ML008":
        new = g.r.choice(["ref_uuid", "touched_at", "seq_no", "row_id", "jitter"])
        coldef = g.r.choice([
            f"uuid {g.kw('DEFAULT')} gen_random_uuid()",
            f"timestamptz {g.kw('DEFAULT')} clock_timestamp()",
            "bigserial",
            f"bigint {g.kw('GENERATED ALWAYS AS IDENTITY')}",
            f"double precision {g.kw('DEFAULT')} random()",
        ])
        return g.lt() + g.stmt(a, lead + g.kw("ADD COLUMN"), new, coldef), {"ML008"}
    if rule == "ML009":
        return g.lt() + g.stmt(a, lead + g.kw("ADD COLUMN"), "region_code", "text", g.kw("NOT NULL")), {"ML009"}
    if rule == "ML010":
        if g.r.random() < 0.5:
            return g.lt() + g.stmt(a, g.kw("RENAME COLUMN"), g.col(c), g.kw("TO"), c + "_v2"), {"ML010"}
        return g.lt() + g.stmt(a, g.kw("RENAME TO"), t + "_archive"), {"ML010"}
    if rule == "ML011":
        return g.lt() + g.stmt(a, lead + g.kw("DROP COLUMN"), g.kw("IF EXISTS"), g.col(c)), {"ML011"}
    if rule == "ML012":
        return g.lt() + g.stmt(g.kw("DROP TABLE"), g.kw("IF EXISTS"), g.tbl(t)), {"ML012"}
    if rule == "ML013":
        return g.lt() + g.stmt(g.kw("TRUNCATE"), g.kw("TABLE"), g.tbl(t)), {"ML013"}
    if rule == "ML014":
        return g.stmt(a, g.kw("ADD COLUMN"), "note", "text"), {"ML014"}
    if rule == "ML015":
        return (g.lt() + g.kw("BEGIN") + ";\n" + g.stmt(a, g.kw("ADD COLUMN"), "legacy_flag", "boolean")
                + g.stmt(g.kw("UPDATE"), g.tbl(t), g.kw("SET"), "legacy_flag = true", g.kw("WHERE"), "id < 5000")
                + g.kw("COMMIT") + ";\n"), {"ML015"}
    if rule == "ML016":
        if g.r.random() < 0.5:
            return g.lt() + g.stmt(g.kw("UPDATE"), g.tbl(t), g.kw("SET"), f"{g.col(c)} = DEFAULT"), {"ML016"}
        return g.lt() + g.stmt(g.kw("DELETE FROM"), g.tbl(t)), {"ML016"}
    if rule == "ML017":
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "gift_wrap", "boolean") + g.stmt(_alter_prefix(g, t), g.kw("ADD COLUMN"), "gift_note", "text"), {"ML017"}
    if rule == "ML018":
        if g.r.random() < 0.5:
            return g.lt() + g.stmt(g.kw("VACUUM FULL"), g.tbl(t)), {"ML018"}
        return g.lt() + g.stmt(g.kw("CLUSTER"), g.tbl(t), g.kw("USING"), idx), {"ML018"}
    if rule == "ML019":
        if g.r.random() < 0.5:
            return g.lt() + g.stmt(g.kw("REINDEX INDEX"), idx), {"ML019"}
        return g.lt() + g.stmt(g.kw("REINDEX TABLE"), g.tbl(t)), {"ML019"}
    if rule == "ML020":
        mode = g.r.choice(["", " IN SHARE MODE", " IN ACCESS EXCLUSIVE MODE", " IN EXCLUSIVE MODE"])
        return g.lt() + "BEGIN;\n" + g.stmt(g.kw("LOCK TABLE"), g.tbl(t) + g.kw(mode)) + "COMMIT;\n", {"ML020"}
    if rule == "ML021":
        kind = g.r.choice(["UNIQUE", "PRIMARY KEY"])
        return g.lt() + g.stmt(a, lead + g.kw("ADD CONSTRAINT"), f"{t}_{c}_key", g.kw(kind), f"({g.col(c)})"), {"ML021"}
    if rule == "ML022":
        return (g.lt() + f"SET statement_timeout = '{g.r.choice([15, 30, 60])}s';\n"
                + g.stmt(g.kw("CREATE INDEX CONCURRENTLY"), idx, g.kw("ON"), g.tbl(t), f"({g.col(c)})")), {"ML022"}
    if rule == "ML900":
        return g.lt() + "SELECT 'unclosed;\n", {"ML900"}
    raise KeyError(rule)


def safe(g: Gen, rule: str) -> str:
    t, cols = g.pick()
    c = g.r.choice(cols)
    idx = f"{t}_{c}_idx{g.r.randint(1, 99)}"
    a = _alter_prefix(g, t)
    if rule in ("ML001", "ML002"):
        return g.lt() + g.stmt(g.kw("CREATE INDEX CONCURRENTLY"), g.kw("IF NOT EXISTS"), idx, g.kw("ON"), g.tbl(t), f"({g.col(c)})")
    if rule == "ML003":
        return g.lt() + g.stmt(g.kw("DROP INDEX CONCURRENTLY"), g.kw("IF EXISTS"), idx)
    if rule == "ML004":
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), c + "_new", "bigint")
    if rule == "ML005":
        chk = f"{t}_{c}_nn"
        return (g.lt() + g.stmt(a, g.kw("ADD CONSTRAINT"), chk, g.kw("CHECK"), f"({g.col(c)} IS NOT NULL)", g.kw("NOT VALID"))
                + g.stmt(_alter_prefix(g, t), g.kw("VALIDATE CONSTRAINT"), chk)
                + g.stmt(_alter_prefix(g, t), g.kw("ALTER COLUMN"), g.col(c), g.kw("SET NOT NULL"))
                + g.stmt(_alter_prefix(g, t), g.kw("DROP CONSTRAINT"), chk))
    if rule == "ML006":
        fk = g.r.choice(list(PARENTS))
        name = f"{t}_{fk}_fk"
        return (g.lt() + g.stmt(a, g.kw("ADD CONSTRAINT"), name, g.kw("FOREIGN KEY"), f"({fk})", g.kw("REFERENCES"), g.tbl(PARENTS[fk]), "(id)", g.kw("NOT VALID"))
                + g.stmt(_alter_prefix(g, t), g.kw("VALIDATE CONSTRAINT"), name))
    if rule == "ML007":
        name = f"{t}_{c}_chk"
        return (g.lt() + g.stmt(a, g.kw("ADD CONSTRAINT"), name, g.kw("CHECK"), f"(length({g.col(c)}::text) < 500)", g.kw("NOT VALID"))
                + g.stmt(_alter_prefix(g, t), g.kw("VALIDATE CONSTRAINT"), name))
    if rule == "ML008":
        coldef = g.r.choice([f"timestamptz {g.kw('DEFAULT')} now()", f"integer {g.kw('DEFAULT')} 0", "text", f"boolean {g.kw('DEFAULT')} false NOT NULL"])
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "added_col", coldef)
    if rule == "ML009":
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "region_code", "text", g.kw("NOT NULL DEFAULT"), "'KY'")
    if rule in ("ML010", "ML011"):
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), c + "_v2", "text")
    if rule == "ML012":
        return g.lt() + g.stmt(g.kw("CREATE TABLE"), f"{t}_scratch", "(id bigint PRIMARY KEY, note text)") + g.stmt(g.kw("DROP TABLE"), f"{t}_scratch")
    if rule == "ML013":
        return g.lt() + g.stmt(g.kw("DELETE FROM"), g.tbl(t), g.kw("WHERE"), "id BETWEEN 1 AND 500")
    if rule == "ML014":
        if g.r.random() < 0.5:
            return "BEGIN;\nSET LOCAL lock_timeout = '2s';\n" + g.stmt(a, g.kw("ADD COLUMN"), "note", "text") + "COMMIT;\n"
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "note", "text")
    if rule == "ML015":
        return (g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "legacy_flag", "boolean")
                + "BEGIN;\n" + g.stmt(g.kw("UPDATE"), g.tbl(t), g.kw("SET"), "legacy_flag = true", g.kw("WHERE"), "id < 5000") + "COMMIT;\n")
    if rule == "ML016":
        return g.lt() + g.stmt(g.kw("UPDATE"), g.tbl(t), g.kw("SET"), f"{g.col(c)} = DEFAULT", g.kw("WHERE"), "id >= 1 AND id < 1001")
    if rule == "ML017":
        return g.lt() + g.stmt(a, g.kw("ADD COLUMN"), "gift_wrap", "boolean,", g.kw("ADD COLUMN"), "gift_note", "text")
    if rule == "ML018":
        return g.lt() + g.stmt(g.kw("VACUUM"), "(ANALYZE)", g.tbl(t))
    if rule == "ML019":
        return g.lt() + g.stmt(g.kw("REINDEX INDEX CONCURRENTLY"), idx)
    if rule == "ML020":
        return g.lt() + "BEGIN;\n" + g.stmt(g.kw("LOCK TABLE"), g.tbl(t), g.kw("IN ROW SHARE MODE")) + "COMMIT;\n"
    if rule == "ML021":
        key = f"{t}_{c}_key"
        return (g.lt() + g.stmt(g.kw("CREATE UNIQUE INDEX CONCURRENTLY"), key, g.kw("ON"), g.tbl(t), f"({g.col(c)})")
                + g.stmt(a, g.kw("ADD CONSTRAINT"), key, g.kw("UNIQUE USING INDEX"), key))
    if rule == "ML022":
        return g.lt() + "SET statement_timeout = 0;\n" + g.stmt(g.kw("CREATE INDEX CONCURRENTLY"), idx, g.kw("ON"), g.tbl(t), f"({g.col(c)})")
    if rule == "ML900":
        return g.lt() + "SELECT 'closed; fine';\n"
    raise KeyError(rule)


HIDDEN_RULES = ("ML001", "ML004", "ML008", "ML016")
# Rules that do not apply to a table created earlier in the same run.
NEW_TABLE_EXEMPT = ("ML001", "ML004", "ML005", "ML006", "ML007", "ML008", "ML009", "ML010", "ML011",
                    "ML012", "ML013", "ML014", "ML015", "ML016", "ML017", "ML021")


def _create(t: str) -> str:
    cols = ", ".join(f"{c} text" for c in TABLES[t])
    return f"CREATE TABLE {t} (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, {cols});\n"


def generate(seed: int = 7, per_rule: int = 12, hard_share: float = 0.34) -> list[Case]:
    from ..rules import RULES

    g = Gen(seed)
    cases: list[Case] = []
    for rule in RULES:
        for i in range(per_rule):
            g.hard = i < round(per_rule * hard_share)
            variant = "hard" if g.hard else "plain"
            sql, exp = risky(g, rule)
            cases.append(Case(f"{rule}-r{i:02d}", rule, "risky", variant, f"-- synthetic bookshop migration {rule} risky #{i}\n" + sql, frozenset(exp)))
            cases.append(Case(f"{rule}-s{i:02d}", rule, "safe", variant, f"-- synthetic bookshop migration {rule} safe #{i}\n" + safe(g, rule), frozenset()))
        # decoys: the risky SQL appears only inside a comment or a string literal
        g.hard = False
        sql, _ = risky(g, rule)
        commented = "".join("-- " + ln + "\n" for ln in sql.splitlines())
        cases.append(Case(f"{rule}-d00", rule, "safe", "decoy", f"-- synthetic decoy {rule}\n" + commented, frozenset()))
        literal = sql.replace("'", "''").replace("\n", " ")
        cases.append(Case(f"{rule}-d01", rule, "safe", "decoy", f"-- synthetic decoy {rule}\nCOMMENT ON TABLE books IS '{literal}';\n", frozenset()))
        if rule in NEW_TABLE_EXEMPT:
            for j in range(2):
                forced = g.force = g.r.choice(sorted(TABLES))
                g.hard = j == 1
                sql, _ = risky(g, rule)
                g.force, g.hard = None, False
                cases.append(Case(f"{rule}-n{j:02d}", rule, "safe", "new-table", f"-- synthetic: {rule} on a table created in the same migration\n" + _create(forced) + sql, frozenset()))
        if rule in HIDDEN_RULES:
            g.hard = False
            sql, exp = risky(g, rule)
            lines = sql.splitlines(keepends=True)
            lead = "".join(ln for ln in lines if ln.upper().startswith("SET "))
            body = "".join(ln for ln in lines if not ln.upper().startswith("SET "))
            cases.append(Case(f"{rule}-h00", rule, "risky", "hidden", f"-- synthetic: {rule} hidden in dynamic SQL\n" + lead + _do_block(body), frozenset(exp)))
    return cases

