import pytest

from migrate_lint.eval.harness import TORTURE, run_torture
from migrate_lint.lexer import normalize_source, tokenize
from migrate_lint.splitter import split_sql


@pytest.mark.parametrize("name,sql,expected,tx", TORTURE, ids=[t[0] for t in TORTURE])
def test_torture(name, sql, expected, tx):
    res = split_sql(sql)
    got = [" ".join(s.text.split()) for s in res.statements]
    assert got == [" ".join(e.split()) for e in expected]
    if tx is not None:
        assert [s.in_transaction for s in res.statements] == tx


def test_torture_runner_all_pass():
    assert all(t["passed"] for t in run_torture())


def test_positions_with_crlf_and_bom():
    res = split_sql("﻿-- c\r\nSELECT 1;\r\n  CREATE INDEX i ON t (a);\r\n")
    assert [(s.line, s.col) for s in res.statements] == [(2, 1), (3, 3)]
    assert res.statements[1].end_line == 3


def test_lone_cr_is_a_newline():
    assert normalize_source("a\rb") == "a\nb"


def test_meta_command_note():
    res = split_sql("\\set ON_ERROR_STOP on\nSELECT 1;\n")
    assert len(res.statements) == 1
    assert any("\\set" in n.message for n in res.notes)


def test_unterminated_string_is_noted():
    res = split_sql("SELECT 'oops;\nSELECT 2;")
    assert len(res.statements) == 1
    assert any("unterminated string" in n.message for n in res.notes)


def test_unterminated_dollar_quote():
    res = split_sql("DO $x$ BEGIN; SELECT 1;")
    assert len(res.statements) == 1
    assert any("unterminated dollar" in n.message for n in res.notes)


def test_unclosed_transaction_note():
    res = split_sql("BEGIN; SELECT 1;")
    assert any("never committed" in n.message for n in res.notes)


def test_transaction_blocks_numbered():
    res = split_sql("BEGIN; SELECT 1; COMMIT; BEGIN WORK; SELECT 2; ROLLBACK; SELECT 3;")
    assert [s.tx_block for s in res.statements] == [1, 1, 1, 2, 2, 2, None]


def test_leading_comments_attach_to_next_statement():
    res = split_sql("-- first\nSELECT 1;\n/* second */ SELECT 2;")
    assert res.statements[0].comments == ["-- first"]
    assert res.statements[1].comments == ["/* second */"]


def test_tokenizer_never_raises_on_garbage():
    for s in ["'", '"', "$$", "$a$", "/*", "E'\\", "U&'", "\\", "$1$", "e'", "--"]:
        tokenize(s)
        split_sql(s)
