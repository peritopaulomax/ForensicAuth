"""Ferramentas da subida: comparacao de auditorias e instalacao isolada dos gatilhos."""

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "backend" / "tools"))

import compare_custody_audits as cmp  # noqa: E402
import install_custody_guards as installer  # noqa: E402


def _case(cid, situation, severity, hashes, invalid=()):
    return {
        "case_id": cid,
        "protocol_number": f"P-{cid}",
        "situation": situation,
        "severity": severity,
        "records": len(hashes),
        "record_hashes": hashes,
        "invalid_signatures": list(invalid),
    }


BEFORE = {
    "cases": [
        _case("a", "ok", 0, {"r1": "h1", "r2": "h2"}),
        _case("b", "origin_key_missing", 2, {"r3": "h3"}),
    ]
}


def test_same_or_better_is_not_worse():
    after = {
        "cases": [
            _case("a", "ok", 0, {"r1": "h1", "r2": "h2", "r9": "h9"}),
            _case("b", "origin_unconfirmed", 1, {"r3": "h3"}),
            _case("c", "ok", 0, {"r4": "h4"}),
        ]
    }
    rows = cmp.compare(BEFORE, after)
    assert not any(r["worse"] for r in rows)
    assert rows[-1].get("new") is True


@pytest.mark.parametrize(
    "after_a, expected",
    [
        (_case("a", "seal_last_record_mismatch", 3, {"r1": "h1", "r2": "h2"}), "gravidade 0 -> 3"),
        (_case("a", "ok", 0, {"r1": "h1"}), "perdeu elos"),
        (_case("a", "ok", 0, {"r1": "h1", "r2": "XX"}), "mudaram de hash"),
        (_case("a", "ok", 0, {"r1": "h1", "r2": "h2"}, invalid=["r2"]), "assinatura"),
    ],
)
def test_worse_cases_are_flagged(after_a, expected):
    rows = cmp.compare(BEFORE, {"cases": [after_a, BEFORE["cases"][1]]})
    assert any(expected in w for w in rows[0]["worse"])


def test_missing_case_is_worse():
    rows = cmp.compare(BEFORE, {"cases": [BEFORE["cases"][0]]})
    assert rows[1]["worse"] == ["caso ausente no relatorio depois"]


def test_install_tool_restores_barrier_on_db_without_triggers(tmp_path):
    url = f"sqlite:///{tmp_path / 'db-pre.sqlite'}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE custody_records (id TEXT PRIMARY KEY, record_hash TEXT)"))
        conn.execute(text("INSERT INTO custody_records VALUES ('1', 'h')"))
    assert installer.main(["--url", url]) == 0
    with pytest.raises(Exception, match="somente insercao"):
        with engine.begin() as conn:
            conn.execute(text("UPDATE custody_records SET record_hash = 'x'"))
    engine.dispose()


def test_install_tool_prints_postgres_sql(capsys):
    assert installer.main(["--print-sql"]) == 0
    sql = capsys.readouterr().out
    assert sql.startswith("BEGIN;") and sql.rstrip().endswith("COMMIT;")
    assert "trg_custody_no_update_delete" in sql and "trg_custody_no_truncate" in sql
