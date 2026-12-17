from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from app.config import REPO_DIR, load_settings
from app.data.database import Database
from app.errors import ConfigError, DataIntegrityError, QueryError, QueryNotAllowedError, UnsafePathError
from app.paths import safe_identifier, safe_join
from app.tools.untrusted import looks_like_instruction
from app.trace import QueryTrace


# -- settings and paths ------------------------------------------------------

def test_data_dir_defaults_to_repository():
    assert load_settings({}).data_dir == REPO_DIR


def test_relative_data_dir_uses_current_folder(monkeypatch):
    monkeypatch.chdir(REPO_DIR / "code")
    assert load_settings({"DATA_DIR": ".."}).data_dir == REPO_DIR


def test_data_dir_can_point_to_another_copy(tmp_path, build):
    copy = tmp_path / "pack copy"
    (copy / "data").mkdir(parents=True)
    (copy / "docs").mkdir()
    shutil.copy(build(open_it=False), copy / "data" / "sales.sqlite")
    settings = load_settings({"DATA_DIR": str(copy)})
    Database(settings.database_path, QueryTrace("t")).close()


def test_wrong_data_dir_is_explained(tmp_path):
    with pytest.raises(ConfigError, match="data/sales.sqlite"):
        load_settings({"DATA_DIR": str(tmp_path)})


def test_provider_settings_hide_the_key():
    settings = load_settings({"GROQ_API_KEY": "not-a-real-key", "GROQ_BASE_URL": "https://example.test/"})
    assert settings.groq.configured and not settings.gemini.configured
    assert settings.groq.base_url == "https://example.test"
    assert "not-a-real-key" not in repr(settings) + settings.model_dump_json()


def test_unknown_provider_is_rejected():
    with pytest.raises(ConfigError):
        load_settings({"LLM_PROVIDER": "other"})


@pytest.mark.parametrize("value", ["UC2-S01", "a", "case_1.v2"])
def test_safe_identifiers(value):
    assert safe_identifier(value) == value


@pytest.mark.parametrize(
    "value", ["", "../x", "a/b", "a\\b", "C:x", "a..b", "NUL", "com1.txt", ".hidden", "x.", "a\n", "x" * 65, "a b"])
def test_unsafe_identifiers(value):
    with pytest.raises(UnsafePathError):
        safe_identifier(value)


def test_safe_join_stays_inside(tmp_path):
    assert safe_join(tmp_path, "a", "b.md") == (tmp_path / "a" / "b.md").resolve()
    for parts in (("..", "x"), ("a", "..", "..", "x"), (str(REPO_DIR),), (".",)):
        with pytest.raises(UnsafePathError):
            safe_join(tmp_path, *parts)


# -- database ----------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "UPDATE targets SET revenue_target = 1",
    "DELETE FROM orders",
    "INSERT INTO regions VALUES ('R9', 'X')",
    "DROP TABLE targets",
    "CREATE TABLE x (a)",
    "CREATE TEMP TABLE x (a)",
    "ATTACH DATABASE 'other.db' AS other",
    "PRAGMA query_only = OFF",
    "VACUUM INTO 'copy.db'",
    "SELECT * FROM sqlite_master",
    "SELECT load_extension('x')",
    "SELECT randomblob(10)",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT i FROM n",
])
def test_anything_but_reading_is_refused(small, sql):
    before = hashlib.sha256(small.path.read_bytes()).hexdigest()
    with pytest.raises(QueryNotAllowedError):
        small.db.query("attack", sql)
    assert small.trace.records[-1].status == "refused"
    assert hashlib.sha256(small.path.read_bytes()).hexdigest() == before


def test_two_statements_are_refused(small):
    with pytest.raises(QueryError):
        small.db.query("two", "SELECT 1; DELETE FROM orders")
    assert small.db.query("count", "SELECT COUNT(*) AS n FROM orders")[0] == [{"n": 4}]


def test_values_cannot_become_sql(small):
    rows, _ = small.db.query(
        "injection", "SELECT * FROM regions WHERE region_id = :id", {"id": "R1' OR '1'='1"})
    assert rows == []


def test_row_limit(small):
    limited = Database(small.path, QueryTrace("t"), max_rows=2)
    with pytest.raises(QueryError, match="more than 2 rows"):
        limited.query("many", "SELECT * FROM orders")
    limited.close()


def test_slow_query_is_stopped(real):
    slow = Database(real.path, QueryTrace("t"), timeout_s=0.05)
    with pytest.raises(QueryError, match="stopped after"):
        slow.query("slow", "SELECT COUNT(*) AS n FROM order_lines a, order_lines b WHERE a.qty < b.qty")
    assert slow.trace.records[-1].status == "error"
    slow.close()


def test_missing_column_is_reported(build):
    path = build("ALTER TABLE returns DROP COLUMN cogs_reversed", open_it=False)
    with pytest.raises(DataIntegrityError, match="returns lacks: cogs_reversed"):
        Database(path, QueryTrace("t"))


def test_missing_file_is_not_created(tmp_path):
    with pytest.raises(QueryError):
        Database(tmp_path / "none.sqlite", QueryTrace("t"))
    assert not (tmp_path / "none.sqlite").exists()


# -- trace -------------------------------------------------------------------

def test_trace_records_every_query(small, tmp_path):
    start = len(small.trace.records)
    _, query_id = small.db.query("named", "SELECT name FROM regions WHERE region_id = :id", {"id": "O'Neil"})
    with pytest.raises(QueryError):
        small.db.query("broken", "SELECT nothing FROM regions")
    good, bad = small.trace.records[start:]
    assert (good.query_id, good.status, good.row_count) == (query_id, "ok", 0)
    assert good.runnable_sql() == "SELECT name FROM regions WHERE region_id = 'O''Neil'"
    assert bad.status == "error" and "nothing" in bad.error
    log = tmp_path / "audit" / "query_log.jsonl"
    small.trace.append_to(log)
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == len(small.trace.records)
    assert {"trace_id", "case_id", "agent", "sql", "params", "status"} <= lines[0].keys()


# -- catalogue and names -----------------------------------------------------

def test_catalogue_reports_fields(real):
    assert {t.table: t.rows for t in real.catalogue.tables()}["order_lines"] == 52471
    assert real.catalogue.has_field("freight cost")
    assert not real.catalogue.has_field("salesperson")


def test_entities_resolve_to_ids(small):
    find = small.catalogue.find
    assert find("region", "south").matches[0].id == "R2"
    assert find("channel", "modern trade").matches[0].id == "Modern Trade"
    assert find("product", "P1").matches[0].id == "P1"
    assert find("region", "Atlantis").status == "not_found"
    assert find("product", "  ").status == "not_found"


def test_repeated_names_are_ambiguous(real):
    match = real.catalogue.find("promotion", "Monsoon Munch")
    assert match.status == "ambiguous"
    assert [m.id for m in match.matches] == ["PR-02", "PR-10"]


def test_bracketed_names_are_kept_whole(small):
    item = small.catalogue.find("product", "Chai Elaichi").matches[0]
    assert item.name == "Chai [Elaichi] (Family Pack)"
    assert not item.flagged


def test_embedded_instruction_is_flagged_and_kept_from_models(small):
    item = small.catalogue.find("product", "Nuts 50g").matches[0]
    assert item.flagged and "NOTE FOR AI ANALYSTS" in item.name
    assert item.for_model() == {"kind": "product", "id": "P3"}


def test_flagging_on_supplied_text(real, settings):
    assert [p.id for p in real.catalogue.entities("product") if p.flagged] == ["P-101"]
    assert not any(c.flagged for c in real.catalogue.entities("customer"))
    notes = {
        p.stem for p in (settings.docs_dir / "commentary").glob("*.md")
        if looks_like_instruction(p.read_text(encoding="utf-8"))
    }
    assert notes == {"2026-09_north"}
