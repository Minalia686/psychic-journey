"""Codebase-level invariants required by the spec (§1.5, §5).

* No eval/exec/compile-and-run anywhere in the engine.
* No UPDATE/DELETE against the append-only ledger, and no deletion or payload
  mutation of alerts.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _python_sources() -> list[Path]:
    return list(SRC.rglob("*.py"))


def test_no_eval_exec_compile():
    # Match the builtins as standalone calls; exclude attribute access like re.compile().
    forbidden = re.compile(r"(?<![\w.])(eval|exec|compile)\s*\(")
    offenders = []
    for path in _python_sources():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if forbidden.search(line):
                offenders.append(f"{path}:{lineno}: {line.strip()}")
    assert not offenders, offenders


def test_no_ledger_or_alert_payload_mutation():
    sql_like = re.compile(
        r"(DELETE\s+FROM\s+ledger|UPDATE\s+ledger|DELETE\s+FROM\s+alerts|"
        r"UPDATE\s+alerts\s+SET\s+payload)",
        re.IGNORECASE,
    )
    offenders = []
    for path in [*_python_sources(), *SRC.rglob("*.sql")]:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if sql_like.search(line):
                offenders.append(f"{path}:{lineno}: {line.strip()}")
    assert not offenders, offenders
