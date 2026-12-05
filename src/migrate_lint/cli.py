"""Command line interface: check, rules, split, eval."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .analyzer import lint
from .config import Config, ConfigError, load
from .loader import discover, read_sql
from .rules import RULES, SEVERITY_ORDER
from .splitter import split_sql

FORMATS = ("text", "json", "sarif", "markdown", "html")


def _write(out: str, dest: str | None) -> None:
    if dest and dest != "-":
        p = Path(dest)
        if p.parent and not p.parent.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(out, encoding="utf-8", newline="\n")
    else:
        stream = sys.stdout
        try:
            stream.write(out)
        except UnicodeEncodeError:
            stream.buffer.write(out.encode("utf-8"))
        stream.flush()


def _load_config(args) -> Config:
    if args.no_config:
        cfg = Config()
    else:
        cfg = load(args.config) if args.config else load(None)
    if args.pg_version is not None:
        cfg.postgres_version = args.pg_version
    if args.assume_transaction:
        cfg.assume_transaction = True
    return cfg


def cmd_check(args) -> int:
    try:
        cfg = _load_config(args)
    except (ConfigError, OSError, ValueError) as exc:
        print(f"migrate-lint: config error: {exc}", file=sys.stderr)
        return 2
    try:
        files = discover(args.paths, include_down=cfg.include_down)
    except FileNotFoundError as exc:
        print(f"migrate-lint: no such file or directory: {exc}", file=sys.stderr)
        return 2
    if not files:
        print("migrate-lint: no .sql files found", file=sys.stderr)
        return 2
    report = lint(files, cfg)
    fmt = args.format
    if fmt == "text":
        color = args.color == "always" or (args.color == "auto" and sys.stdout.isatty() and not os.environ.get("NO_COLOR") and not args.output)
        from .output import render_text
        out = render_text(report, show_suppressed=args.show_suppressed, color=color)
    elif fmt == "json":
        from .output import render_json
        out = render_json(report)
    elif fmt == "sarif":
        from .output import render_sarif
        out = render_sarif(report)
    elif fmt == "markdown":
        from .output import render_markdown
        out = render_markdown(report)
    else:
        from .html_report import render_html
        out = render_html(report)
    _write(out, args.output)
    if args.fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[args.fail_on]
    return 1 if any(SEVERITY_ORDER[f.severity] >= threshold for f in report.active) else 0


def cmd_rules(args) -> int:
    lines = []
    for r in RULES.values():
        if args.format == "markdown":
            lines.append(f"| `{r.id}` | {r.name} | {r.severity} | {r.lock} | {r.summary} |")
        else:
            lines.append(f"{r.id}  {r.name}  [{r.severity}]")
            lines.append(f"    lock: {r.lock}")
            lines.append(f"    {r.summary}")
            if args.verbose:
                lines.append(f"    why:  {r.why}")
                lines += ["    safe: " + ln if i == 0 else "          " + ln for i, ln in enumerate(r.safe.splitlines())]
    if args.format == "markdown":
        lines = ["| Id | Name | Default severity | Lock | What it flags |", "|---|---|---|---|---|", *lines]
    _write("\n".join(lines) + "\n", None)
    return 0


def cmd_split(args) -> int:
    try:
        text = read_sql(Path(args.file))
    except OSError as exc:
        print(f"migrate-lint: {exc}", file=sys.stderr)
        return 2
    res = split_sql(text)
    out = []
    for st in res.statements:
        tx = f"tx#{st.tx_block}" if st.tx_block is not None else "autocommit"
        flag = "" if st.terminated else " (no semicolon)"
        out.append(f"--- [{st.index + 1}] line {st.line}:{st.col}-{st.end_line}:{st.end_col} {tx}{flag}")
        out.append(st.text)
    for n in res.notes:
        out.append(f"note {n.line}:{n.col}: {n.message}")
    out.append(f"{len(res.statements)} statement(s)")
    _write("\n".join(out) + "\n", None)
    return 0


def cmd_eval(args) -> int:
    from .eval.harness import format_tables, run_eval
    result = run_eval(seed=args.seed, per_rule=args.per_rule, write_dir=args.write_corpus)
    _write(format_tables(result, args.format), args.output)
    return 0 if result["all_splitter_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="migrate-lint", description="Offline PostgreSQL migration safety linter.")
    p.add_argument("--version", action="version", version=f"migrate-lint {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="lint migration files or directories")
    c.add_argument("paths", nargs="+")
    c.add_argument("-f", "--format", choices=FORMATS, default="text")
    c.add_argument("-o", "--output", help="write to this file instead of stdout")
    c.add_argument("-c", "--config", help="TOML config (default: ./migrate-lint.toml or [tool.migrate-lint] in ./pyproject.toml)")
    c.add_argument("--no-config", action="store_true", help="ignore config files")
    c.add_argument("--pg-version", type=int, help="target PostgreSQL major version (overrides config)")
    c.add_argument("--assume-transaction", action="store_true", help="the runner wraps each file in a transaction")
    c.add_argument("--fail-on", choices=("error", "warning", "info", "never"), default="error")
    c.add_argument("--show-suppressed", action="store_true")
    c.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("rules", help="list rules")
    r.add_argument("-v", "--verbose", action="store_true")
    r.add_argument("-f", "--format", choices=("text", "markdown"), default="text")
    r.set_defaults(func=cmd_rules)

    s = sub.add_parser("split", help="show how a file is split into statements")
    s.add_argument("file")
    s.set_defaults(func=cmd_split)

    e = sub.add_parser("eval", help="run the synthetic evaluation")
    e.add_argument("--seed", type=int, default=7)
    e.add_argument("--per-rule", type=int, default=12, help="planted cases per rule (risky and safe each)")
    e.add_argument("-f", "--format", choices=("text", "markdown", "json"), default="text")
    e.add_argument("-o", "--output")
    e.add_argument("--write-corpus", help="also write the generated corpus to this directory")
    e.set_defaults(func=cmd_eval)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
