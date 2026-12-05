"""Score the linter on the synthetic corpus and run splitter torture tests."""

from __future__ import annotations

import json
from pathlib import Path

from ..analyzer import lint_text
from ..rules import RULES
from ..splitter import split_sql
from .corpus import generate

# (name, sql, expected statement texts after whitespace collapse, expected tx flags or None)
TORTURE: list[tuple[str, str, list[str], list[bool] | None]] = [
    ("semicolon in single quotes", "SELECT 'a;b';SELECT 2;", ["SELECT 'a;b'", "SELECT 2"], None),
    ("doubled quote escape", "SELECT 'it''s; ok'; SELECT 1;", ["SELECT 'it''s; ok'", "SELECT 1"], None),
    ("backslash is literal in standard strings", "SELECT 'C:\\path\\'; SELECT 3;", ["SELECT 'C:\\path\\'", "SELECT 3"], None),
    ("E string with escaped quote", "SELECT E'it\\'s; ok'; SELECT 4;", ["SELECT E'it\\'s; ok'", "SELECT 4"], None),
    ("E string with escaped backslash before quote", "SELECT e'a\\\\'; SELECT 5;", ["SELECT e'a\\\\'", "SELECT 5"], None),
    ("identifier ending in e is not an E string", "SELECT name'x' FROM t; SELECT 6;", ["SELECT name'x' FROM t", "SELECT 6"], None),
    ("double-quoted identifier with semicolon", 'CREATE TABLE "we;ird" (id int); SELECT 7;', ['CREATE TABLE "we;ird" (id int)', "SELECT 7"], None),
    ("doubled double quote", 'SELECT 1 AS "a"";b"; SELECT 8;', ['SELECT 1 AS "a"";b"', "SELECT 8"], None),
    ("empty dollar quote", "DO $$ BEGIN PERFORM 1; END $$; SELECT 9;", ["DO $$ BEGIN PERFORM 1; END $$", "SELECT 9"], None),
    ("tagged dollar quote containing $$", "CREATE FUNCTION f() RETURNS text AS $fn$ SELECT '$$;'; $fn$ LANGUAGE sql; SELECT 10;",
     ["CREATE FUNCTION f() RETURNS text AS $fn$ SELECT '$$;'; $fn$ LANGUAGE sql", "SELECT 10"], None),
    ("nested tags", "DO $a$ BEGIN EXECUTE $b$ SELECT 1; $b$; END $a$; SELECT 11;", ["DO $a$ BEGIN EXECUTE $b$ SELECT 1; $b$; END $a$", "SELECT 11"], None),
    ("positional parameter is not a dollar quote", "PREPARE p AS SELECT $1; SELECT 12;", ["PREPARE p AS SELECT $1", "SELECT 12"], None),
    ("identifier containing $", "SELECT a$b FROM t; SELECT 13;", ["SELECT a$b FROM t", "SELECT 13"], None),
    ("line comment with semicolon", "SELECT 1 -- not; a split\n; SELECT 14;", ["SELECT 1", "SELECT 14"], None),
    ("nested block comment", "SELECT /* a /* b; */ c; */ 15; SELECT 16;", ["SELECT /* a /* b; */ c; */ 15", "SELECT 16"], None),
    ("psql meta-command skipped", "\\set ON_ERROR_STOP on\nSELECT 17;\n\\echo done\n", ["SELECT 17"], None),
    ("meta-command ends a statement", "SELECT 18 \\gexec\nSELECT 19;", ["SELECT 18", "SELECT 19"], None),
    ("CRLF and BOM", "\ufeffSELECT 20;\r\nSELECT 21;\r\n", ["SELECT 20", "SELECT 21"], None),
    ("BEGIN ATOMIC body", "CREATE FUNCTION g(a int) RETURNS int LANGUAGE sql BEGIN ATOMIC SELECT CASE WHEN a > 0 THEN 1 ELSE 0 END; SELECT 2; END; SELECT 22;",
     ["CREATE FUNCTION g(a int) RETURNS int LANGUAGE sql BEGIN ATOMIC SELECT CASE WHEN a > 0 THEN 1 ELSE 0 END; SELECT 2; END", "SELECT 22"], None),
    ("transaction tracking", "BEGIN; CREATE INDEX i ON t(a); COMMIT; CREATE INDEX j ON t(b);",
     ["BEGIN", "CREATE INDEX i ON t(a)", "COMMIT", "CREATE INDEX j ON t(b)"], [True, True, True, False]),
    ("START TRANSACTION and END", "START TRANSACTION ISOLATION LEVEL SERIALIZABLE; SELECT 1; END; SELECT 2;",
     ["START TRANSACTION ISOLATION LEVEL SERIALIZABLE", "SELECT 1", "END", "SELECT 2"], [True, True, True, False]),
    ("ROLLBACK TO SAVEPOINT keeps the block open", "BEGIN; SAVEPOINT s; ROLLBACK TO SAVEPOINT s; SELECT 1; COMMIT;",
     ["BEGIN", "SAVEPOINT s", "ROLLBACK TO SAVEPOINT s", "SELECT 1", "COMMIT"], [True, True, True, True, True]),
    ("missing final semicolon", "SELECT 1;\nSELECT 2", ["SELECT 1", "SELECT 2"], None),
    ("empty statements", ";;SELECT 1;;", ["SELECT 1"], None),
    ("U& string and identifier", "SELECT U&'d\\0061t;a', U&\"d;x\"; SELECT 25;", ["SELECT U&'d\\0061t;a', U&\"d;x\"", "SELECT 25"], None),
    ("unicode identifiers", "CREATE TABLE b\u00fccher (t\u00edtulo text); SELECT 26;", ["CREATE TABLE b\u00fccher (t\u00edtulo text)", "SELECT 26"], None),
]


def _collapse(s: str) -> str:
    return " ".join(s.split())


def run_torture() -> list[dict]:
    out = []
    for name, sql, expected, tx in TORTURE:
        res = split_sql(sql)
        got = [_collapse(s.text) for s in res.statements]
        ok = got == [_collapse(e) for e in expected]
        if ok and tx is not None:
            ok = [s.in_transaction for s in res.statements] == tx
        out.append({"name": name, "passed": ok, "expected": expected, "got": got})
    return out


def run_eval(seed: int = 7, per_rule: int = 12, write_dir: str | None = None) -> dict:
    cases = generate(seed=seed, per_rule=per_rule)
    stats = {rid: {"tp": 0, "fp": 0, "fn": 0} for rid in RULES}
    by_variant: dict[str, dict[str, int]] = {}
    misses: list[dict] = []
    for case in cases:
        report = lint_text(case.sql, path=f"{case.id}.sql")
        got = {f.rule for f in report.active}
        v = by_variant.setdefault(f"{case.kind}/{case.variant}", {"cases": 0, "exact": 0})
        v["cases"] += 1
        v["exact"] += int(got == set(case.expected))
        for rid in got & case.expected:
            stats[rid]["tp"] += 1
        for rid in got - case.expected:
            stats[rid]["fp"] += 1
        for rid in case.expected - got:
            stats[rid]["fn"] += 1
        if got != set(case.expected):
            misses.append({"id": case.id, "variant": case.variant, "expected": sorted(case.expected), "got": sorted(got)})
    if write_dir:
        root = Path(write_dir)
        for case in cases:
            d = root / case.rule
            d.mkdir(parents=True, exist_ok=True)
            head = f"-- expect: {','.join(sorted(case.expected)) or 'none'}\n"
            (d / f"{case.id}.sql").write_text(head + case.sql, encoding="utf-8", newline="\n")
    rows = []
    tot = {"tp": 0, "fp": 0, "fn": 0}
    for rid, s in stats.items():
        for k in tot:
            tot[k] += s[k]
        rows.append({"rule": rid, "name": RULES[rid].name, **s, **_pr(s)})
    torture = run_torture()
    return {
        "seed": seed,
        "per_rule": per_rule,
        "cases": len(cases),
        "risky": sum(c.kind == "risky" for c in cases),
        "safe": sum(c.kind == "safe" for c in cases),
        "rules": rows,
        "micro": {**tot, **_pr(tot)},
        "variants": by_variant,
        "misses": misses,
        "torture": torture,
        "all_splitter_passed": all(t["passed"] for t in torture),
    }


def _pr(s: dict) -> dict:
    p = s["tp"] / (s["tp"] + s["fp"]) if s["tp"] + s["fp"] else None
    r = s["tp"] / (s["tp"] + s["fn"]) if s["tp"] + s["fn"] else None
    return {"precision": p, "recall": r}


def _f(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def format_tables(res: dict, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(res, indent=2) + "\n"
    md = fmt == "markdown"
    out = []
    head = f"Synthetic corpus: seed {res['seed']}, {res['cases']} cases ({res['risky']} risky, {res['safe']} safe)"
    out.append(f"**{head}**\n" if md else head)
    if md:
        out += ["| Rule | Name | TP | FP | FN | Precision | Recall |", "|---|---|---:|---:|---:|---:|---:|"]
        for r in res["rules"]:
            out.append(f"| {r['rule']} | {r['name']} | {r['tp']} | {r['fp']} | {r['fn']} | {_f(r['precision'])} | {_f(r['recall'])} |")
        m = res["micro"]
        out.append(f"| **all** | micro average | {m['tp']} | {m['fp']} | {m['fn']} | {_f(m['precision'])} | {_f(m['recall'])} |")
        out += ["", "| Case group | Cases | Exactly right |", "|---|---:|---:|"]
        for k, v in sorted(res["variants"].items()):
            out.append(f"| {k} | {v['cases']} | {v['exact']} |")
        passed = sum(t["passed"] for t in res["torture"])
        out += ["", f"**Splitter torture tests: {passed}/{len(res['torture'])} passed**", "", "| Test | Result |", "|---|---|"]
        for t in res["torture"]:
            out.append(f"| {t['name']} | {'pass' if t['passed'] else 'FAIL'} |")
    else:
        out.append(f"{'rule':7} {'name':42} {'tp':>4} {'fp':>4} {'fn':>4} {'prec':>6} {'recall':>6}")
        for r in res["rules"]:
            out.append(f"{r['rule']:7} {r['name']:42} {r['tp']:>4} {r['fp']:>4} {r['fn']:>4} {_f(r['precision']):>6} {_f(r['recall']):>6}")
        m = res["micro"]
        out.append(f"{'all':7} {'micro average':42} {m['tp']:>4} {m['fp']:>4} {m['fn']:>4} {_f(m['precision']):>6} {_f(m['recall']):>6}")
        out.append("")
        for k, v in sorted(res["variants"].items()):
            out.append(f"{k:16} {v['exact']}/{v['cases']} exactly right")
        passed = sum(t["passed"] for t in res["torture"])
        out.append(f"\nsplitter torture tests: {passed}/{len(res['torture'])} passed")
        for t in res["torture"]:
            if not t["passed"]:
                out.append(f"  FAIL {t['name']}: expected {t['expected']} got {t['got']}")
        if res["misses"]:
            out.append(f"\n{len(res['misses'])} case(s) not exactly right:")
            for m in res["misses"][:40]:
                out.append(f"  {m['id']} ({m['variant']}): expected {m['expected']} got {m['got']}")
    return "\n".join(out) + "\n"
