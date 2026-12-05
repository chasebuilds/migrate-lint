import json
from pathlib import Path

import pytest

from migrate_lint.analyzer import lint_text
from migrate_lint.cli import main
from migrate_lint.html_report import render_html
from migrate_lint.loader import discover
from migrate_lint.output import render_json, render_markdown, render_sarif, render_text

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "bookshop"


def write(p: Path, text: str, encoding="utf-8") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(encoding))
    return p


def test_flyway_order_and_undo_skipped(tmp_path):
    for name in ["V10__ten.sql", "V2__two.sql", "V1_1__one_one.sql", "R__view.sql", "U2__undo.sql", "V1__one.sql"]:
        write(tmp_path / name, "SELECT 1;")
    names = [Path(f.display).name for f in discover([tmp_path])]
    assert names == ["V1__one.sql", "V1_1__one_one.sql", "V2__two.sql", "V10__ten.sql", "R__view.sql"]
    assert len(discover([tmp_path], include_down=True)) == 6


def test_numbered_and_folder_layouts(tmp_path):
    write(tmp_path / "20240110_b" / "up.sql", "SELECT 1;")
    write(tmp_path / "20240110_b" / "down.sql", "SELECT 1;")
    write(tmp_path / "20240102_a" / "migration.sql", "SELECT 1;")
    write(tmp_path / "9_x.sql", "SELECT 1;")
    write(tmp_path / "10_y.down.sql", "SELECT 1;")
    files = discover([tmp_path])
    assert [f.path.relative_to(tmp_path).as_posix() for f in files] == ["9_x.sql", "20240102_a/migration.sql", "20240110_b/up.sql"]
    assert all(f.display.startswith(tmp_path.as_posix()) for f in files)
    assert [f.layout for f in files] == ["numbered", "folder", "folder"]


def test_crlf_bom_and_utf16(tmp_path):
    write(tmp_path / "1.sql", "﻿SET lock_timeout='1s';\r\nCREATE INDEX i ON books (a);\r\n")
    write(tmp_path / "2.sql", "SET lock_timeout='1s';\r\nTRUNCATE books;\r\n", encoding="utf-16")
    rep = __import__("migrate_lint.analyzer", fromlist=["lint"]).lint(discover([tmp_path]))
    assert [(f.rule, f.line, f.col) for f in rep.active] == [("ML001", 2, 1), ("ML013", 2, 1)]


def test_missing_path_exit_code(tmp_path, capsys):
    assert main(["check", str(tmp_path / "nope.sql")]) == 2


def test_cli_exit_codes(tmp_path, capsys):
    f = write(tmp_path / "1.sql", "SET lock_timeout='1s';\nALTER TABLE books DROP COLUMN a;\n")
    assert main(["check", str(f), "--no-config"]) == 0
    assert main(["check", str(f), "--no-config", "--fail-on", "warning"]) == 1
    assert main(["check", str(f), "--no-config", "--fail-on", "never"]) == 0
    g = write(tmp_path / "2.sql", "TRUNCATE books;")
    assert main(["check", str(g), "--no-config"]) == 1


def test_cli_examples_and_outputs(tmp_path, capsys):
    cfg = str(EXAMPLES / "migrate-lint.toml")
    for fmt in ["json", "sarif", "markdown", "html", "text"]:
        out = tmp_path / f"r.{fmt}"
        code = main(["check", str(EXAMPLES / "migrations"), "-c", cfg, "-f", fmt, "-o", str(out)])
        assert code == 1
        assert out.read_text(encoding="utf-8")
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["summary"]["error"] >= 5 and data["summary"]["suppressed"] == 2
    assert main(["check", str(EXAMPLES / "fixed"), "-c", cfg, "--fail-on", "info"]) == 0


def test_sarif_shape():
    rep = lint_text("SET lock_timeout='1s';\n  CREATE INDEX i ON books (a);\n", path="db/1.sql")
    doc = json.loads(render_sarif(rep))
    assert doc["version"] == "2.1.0"
    run = doc["runs"][0]
    res = run["results"][0]
    assert res["ruleId"] == "ML001" and res["level"] == "warning"
    region = res["locations"][0]["physicalLocation"]["region"]
    assert (region["startLine"], region["startColumn"]) == (2, 3)
    assert region["endColumn"] > region["startColumn"]
    assert run["tool"]["driver"]["rules"][res["ruleIndex"]]["id"] == "ML001"


def test_sarif_uris(tmp_path):
    rel = json.loads(render_sarif(lint_text("TRUNCATE books;", path="db/my file.sql")))
    loc = rel["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]
    assert loc == {"uri": "db/my%20file.sql", "uriBaseId": "%SRCROOT%"}
    absolute = (tmp_path / "1.sql").as_posix()
    doc = json.loads(render_sarif(lint_text("TRUNCATE books;", path=absolute)))
    uri = doc["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri.startswith("file:///") and uri.endswith("/1.sql")


def test_sarif_suppression():
    rep = lint_text("SET lock_timeout='1s';\n-- migrate-lint: ignore ML013 -- staging only\nTRUNCATE books;")
    res = json.loads(render_sarif(rep))["runs"][0]["results"][0]
    assert res["suppressions"][0]["kind"] == "inSource"


def test_markdown_and_text():
    rep = lint_text("TRUNCATE books;")
    md = render_markdown(rep)
    assert "| error |" in md and "ML013" in md and "```sql" in md
    assert "No risky statements" in render_markdown(lint_text("SELECT 1;"))
    assert "<memory>:1:1: error ML013" in render_text(rep)
    assert json.loads(render_json(rep))["summary"]["error"] == 1


def test_html_is_self_contained():
    rep = lint_text("TRUNCATE books;\nSELECT '</script><script>alert(1)</script>';")
    page = render_html(rep)
    assert "http://" not in page.replace("http://www.w3.org", "")
    assert "https://" not in page.replace("https://www.postgresql.org", "")
    assert "<link" not in page and "@import" not in page
    assert "</script><script>alert" not in page
    assert "prefers-color-scheme: dark" in page and 'data-theme="dark"' in page
    assert "backdrop-filter" in page


def test_split_and_rules_commands(tmp_path, capsys):
    f = write(tmp_path / "x.sql", "\\set x 1\nBEGIN;\nSELECT 'a;b';\nCOMMIT;\n")
    assert main(["split", str(f)]) == 0
    out = capsys.readouterr().out
    assert "3 statement(s)" in out and "tx#1" in out and "\\set skipped" in out
    assert main(["rules", "-v"]) == 0
    assert "ML022" in capsys.readouterr().out
    assert main(["rules", "-f", "markdown"]) == 0


def test_pyproject_config_section(tmp_path, monkeypatch):
    write(tmp_path / "pyproject.toml", '[tool.migrate-lint]\npostgres_version = 10\n')
    write(tmp_path / "m" / "1.sql", "SET lock_timeout='1s';\nALTER TABLE books ADD COLUMN a int DEFAULT 1;\n")
    monkeypatch.chdir(tmp_path)
    assert main(["check", "m"]) == 1
    assert main(["check", "m", "--pg-version", "16"]) == 0


def test_bad_config_exit_code(tmp_path, capsys):
    cfg = write(tmp_path / "c.toml", "[[ignore]]\nrule = 'ML001'\n")
    f = write(tmp_path / "1.sql", "SELECT 1;")
    assert main(["check", str(f), "-c", str(cfg)]) == 2
    assert "reason is required" in capsys.readouterr().err


@pytest.mark.parametrize("ext", [".py", ".md", ".toml", ".sql", ".yml", ".html", ".txt"])
def test_no_em_dash_in_repo(ext):
    bad = chr(0x2014)
    for p in ROOT.rglob(f"*{ext}"):
        if any(part in (".venv", "build", ".git") for part in p.parts):
            continue
        assert bad not in p.read_text(encoding="utf-8", errors="ignore"), p
