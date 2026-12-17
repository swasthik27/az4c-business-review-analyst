"""Record of every query a run makes."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

_PARAM = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")


class QueryRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    query_id: str
    trace_id: str
    case_id: str | None
    agent: str
    name: str
    sql: str
    params: dict[str, str | int | float | None]
    started_at: str
    duration_ms: float
    row_count: int
    status: Literal["ok", "refused", "error"]
    error: str | None = None

    def runnable_sql(self) -> str:
        """The statement with its values filled in, so a person can rerun it. For display only."""

        def literal(match: re.Match) -> str:
            if match.group(1) not in self.params:
                return match.group(0)
            value = self.params[match.group(1)]
            if value is None:
                return "NULL"
            if isinstance(value, (int, float)):
                return repr(value)
            return "'" + value.replace("'", "''") + "'"

        return _PARAM.sub(literal, " ".join(self.sql.split()))


class QueryTrace:
    """Collects the queries of one run in order. Nothing is written until asked."""

    def __init__(self, trace_id: str, case_id: str | None = None, agent: str = "metric_engine") -> None:
        self.trace_id = trace_id
        self.case_id = case_id
        self.agent = agent
        self._records: list[QueryRecord] = []

    @property
    def records(self) -> tuple[QueryRecord, ...]:
        return tuple(self._records)

    def add(self, **fields) -> QueryRecord:
        record = QueryRecord(
            query_id=f"Q{len(self._records) + 1}",
            trace_id=self.trace_id,
            case_id=self.case_id,
            agent=self.agent,
            **fields,
        )
        self._records.append(record)
        return record

    def append_to(self, path: Path) -> None:
        """Append one JSON line per query."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            for record in self._records:
                handle.write(json.dumps(record.model_dump(), ensure_ascii=False) + "\n")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")
