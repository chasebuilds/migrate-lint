from migrate_lint.cli import main
from migrate_lint.eval.corpus import HIDDEN_RULES, generate
from migrate_lint.eval.harness import format_tables, run_eval


def test_corpus_is_deterministic():
    a = [(c.id, c.sql) for c in generate(seed=3, per_rule=4)]
    b = [(c.id, c.sql) for c in generate(seed=3, per_rule=4)]
    assert a == b


def test_eval_numbers():
    res = run_eval(seed=7, per_rule=12)
    assert res["all_splitter_passed"]
    assert res["micro"]["fp"] == 0
    # the only misses are the planted DO-block cases the linter cannot see
    assert {m["id"] for m in res["misses"]} == {f"{r}-h00" for r in HIDDEN_RULES}
    assert "| ML001 |" in format_tables(res, "markdown")


def test_eval_other_seed_and_corpus_dump(tmp_path, capsys):
    assert main(["eval", "--seed", "11", "--per-rule", "6", "--write-corpus", str(tmp_path)]) == 0
    files = list(tmp_path.rglob("*.sql"))
    assert files and all(f.read_text(encoding="utf-8").startswith("-- expect:") for f in files)
