"""Text, JSON, SARIF 2.1.0 and markdown renderers. HTML lives in html_report.py."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from . import __version__
from .analyzer import Report
from .rules import RULES, SEVERITY_ORDER

_SARIF_LEVEL = {"error": "error", "warning": "warning", "info": "note"}


def _sorted(findings):
    return sorted(findings, key=lambda f: (f.path, f.line, f.col, f.rule))


def render_text(report: Report, show_suppressed: bool = False, color: bool = False) -> str:
    def paint(s: str, code: str) -> str:
        return f"\x1b[{code}m{s}\x1b[0m" if color else s

    sev_code = {"error": "31", "warning": "33", "info": "36"}
    lines: list[str] = []
    for f in _sorted(report.active):
        lines.append(f"{f.path}:{f.line}:{f.col}: {paint(f.severity, sev_code[f.severity])} {f.rule} {f.name}: {f.message}")
        lines.append(f"    lock: {f.lock}")
        lines.append(f"    sql:  {f.snippet}")
    for fr in report.files:
        for n in fr.notes:
            if not n.message.startswith("unterminated"):
                lines.append(f"{fr.path}:{n.line}:{n.col}: note: {n.message}")
    if show_suppressed:
        for f in _sorted(report.suppressed):
            lines.append(f"{f.path}:{f.line}:{f.col}: suppressed {f.rule} {f.name}: {f.suppressed}")
    c = report.counts()
    stmts = sum(fr.statements for fr in report.files)
    lines.append(
        f"{len(report.files)} file(s), {stmts} statement(s): {c['error']} error(s), {c['warning']} warning(s), "
        f"{c['info']} info, {len(report.suppressed)} suppressed"
    )
    return "\n".join(lines) + "\n"


def report_dict(report: Report) -> dict:
    cfg = report.config
    return {
        "tool": "migrate-lint",
        "version": __version__,
        "config": {
            "source": cfg.source,
            "postgres_version": cfg.postgres_version,
            "large_table_rows": cfg.large_table_rows,
            "assume_transaction": cfg.assume_transaction,
        },
        "summary": {**report.counts(), "suppressed": len(report.suppressed), "files": len(report.files),
                    "statements": sum(fr.statements for fr in report.files)},
        "files": [
            {"path": fr.path, "layout": fr.layout, "statements": fr.statements, "transactions": fr.transactions,
             "notes": [{"line": n.line, "col": n.col, "message": n.message} for n in fr.notes]}
            for fr in report.files
        ],
        "findings": [f.to_dict() for f in _sorted(report.findings)],
    }


def render_json(report: Report) -> str:
    return json.dumps(report_dict(report), indent=2) + "\n"


def _artifact(path: str) -> dict:
    p = Path(path)
    if p.is_absolute():
        return {"uri": p.as_uri()}
    return {"uri": quote(path.replace("\\", "/")), "uriBaseId": "%SRCROOT%"}


def render_sarif(report: Report) -> str:
    used = sorted({f.rule for f in report.findings})
    rule_index = {rid: i for i, rid in enumerate(used)}
    rules = []
    for rid in used:
        r = RULES[rid]
        rules.append({
            "id": r.id,
            "name": r.name,
            "shortDescription": {"text": r.summary},
            "fullDescription": {"text": r.why},
            "help": {"text": f"Lock: {r.lock}\nSafe pattern:\n{r.safe}",
                     "markdown": f"**Lock:** {r.lock}\n\n**Safe pattern:**\n\n```sql\n{r.safe}\n```"},
            "defaultConfiguration": {"level": _SARIF_LEVEL[r.severity]},
            **({"helpUri": r.docs[0]} if r.docs else {}),
        })
    results = []
    for f in _sorted(report.findings):
        res = {
            "ruleId": f.rule,
            "ruleIndex": rule_index[f.rule],
            "level": _SARIF_LEVEL[f.severity],
            "message": {"text": f"{f.message} Lock: {f.lock}."},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": _artifact(f.path),
                    "region": {"startLine": f.line, "startColumn": f.col, "endLine": f.end_line, "endColumn": f.end_col + 1},
                }
            }],
        }
        if f.suppressed:
            res["suppressions"] = [{"kind": "inSource" if f.suppressed_by == "inline" else "external", "justification": f.suppressed}]
        results.append(res)
    doc = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "migrate-lint", "version": __version__, "rules": rules}},
            "columnKind": "unicodeCodePoints",
            "results": results,
        }],
    }
    return json.dumps(doc, indent=2) + "\n"


def _md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Report, max_findings: int = 50) -> str:
    c = report.counts()
    head = "### migrate-lint"
    if not report.active:
        return f"{head}\n\nNo risky statements found in {len(report.files)} migration file(s).\n"
    status = "blocking" if c["error"] else "review"
    out = [head, "", f"**{c['error']} error(s), {c['warning']} warning(s), {c['info']} info** in {len(report.files)} file(s) ({status}).", ""]
    out += ["| Severity | Rule | Location | Finding | Lock |", "|---|---|---|---|---|"]
    active = sorted(report.active, key=lambda f: (-SEVERITY_ORDER[f.severity], f.path, f.line))
    for f in active[:max_findings]:
        out.append(f"| {f.severity} | `{f.rule}` {f.name} | `{f.path}:{f.line}` | {_md_escape(f.message)} | {_md_escape(f.lock)} |")
    if len(active) > max_findings:
        out.append(f"\n{len(active) - max_findings} more finding(s) not shown.")
    out += ["", "<details><summary>Safe patterns</summary>", ""]
    for rid in sorted({f.rule for f in active}):
        r = RULES[rid]
        out += [f"**{rid} {r.name}**: {r.why}", "", "```sql", r.safe, "```", ""]
    out.append("</details>")
    if report.suppressed:
        out += ["", f"{len(report.suppressed)} finding(s) suppressed with a recorded reason."]
    return "\n".join(out) + "\n"
