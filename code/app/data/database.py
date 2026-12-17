"""Read-only access to sales.sqlite.

Four independent layers keep the source data safe:
1. the file is opened with mode=ro;
2. PRAGMA query_only refuses writes on the connection;
3. an authoriser allows only SELECT, the approved tables and a few functions;
4. every query has a time limit and a row limit.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Mapping
from pathlib import Path

from app.errors import DataIntegrityError, QueryError, QueryNotAllowedError
from app.trace import QueryTrace, utc_now

EXPECTED_SCHEMA: dict[str, frozenset[str]] = {
    "regions": frozenset({"region_id", "name"}),
    "customers": frozenset({"customer_id", "name", "region_id", "channel"}),
    "products": frozenset({"product_id", "name", "category", "brand"}),
    "orders": frozenset({"order_id", "customer_id", "order_date", "region_id", "freight_cost"}),
    "order_lines": frozenset(
        {"order_id", "line_no", "product_id", "qty", "list_price", "discount_amount", "net_revenue", "cogs"}
    ),
    "returns": frozenset(
        {"return_id", "order_id", "line_no", "return_date", "qty", "return_reason", "refund_amount", "cogs_reversed"}
    ),
    "promotions": frozenset({"promo_id", "name", "region_id", "start_date", "end_date", "discount_pct"}),
    "targets": frozenset({"region_id", "month", "revenue_target", "gross_margin_target_pct"}),
}
ALLOWED_FUNCTIONS = frozenset({"sum", "count", "min", "max", "round", "substr", "coalesce", "abs"})

_REFUSED = (sqlite3.SQLITE_AUTH, sqlite3.SQLITE_READONLY)

Value = str | int | float | None


def _authorise(action: int, arg1: str | None, arg2: str | None, _db: str | None, _source: str | None) -> int:
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and arg1 in EXPECTED_SCHEMA:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in ALLOWED_FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class Database:
    def __init__(self, path: Path, trace: QueryTrace, timeout_s: float = 15.0, max_rows: int = 200_000) -> None:
        self.trace = trace
        self._timeout_s = timeout_s
        self._max_rows = max_rows
        try:
            self._con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise QueryError(f"Cannot open the sales database: {exc}") from exc
        try:
            self.columns = self._read_columns()
            self._con.execute("PRAGMA query_only = ON")
            for table, needed in EXPECTED_SCHEMA.items():
                missing = needed - set(self.columns[table])
                if missing:
                    raise DataIntegrityError(f"Table {table} lacks: {', '.join(sorted(missing))}")
        except sqlite3.Error as exc:
            self.close()
            raise QueryError(f"Cannot read the sales database: {exc}") from exc
        except DataIntegrityError:
            self.close()
            raise
        self._con.set_authorizer(_authorise)

    def _read_columns(self) -> dict[str, tuple[str, ...]]:
        return {t: tuple(r[1] for r in self._con.execute(f'PRAGMA table_info("{t}")')) for t in EXPECTED_SCHEMA}

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._con.close()

    def query(
        self, name: str, sql: str, params: Mapping[str, Value] | None = None
    ) -> tuple[list[dict[str, Value]], str]:
        """Run one SELECT. Returns the rows and the ID of the query in the trace."""
        params = dict(params or {})
        started, clock = utc_now(), time.monotonic()
        deadline = clock + self._timeout_s
        timed_out = False

        def check_time() -> int:
            nonlocal timed_out
            timed_out = time.monotonic() > deadline
            return int(timed_out)

        def record(status: str, rows: int = 0, error: str | None = None) -> str:
            return self.trace.add(
                name=name, sql=sql, params=params, started_at=started,
                duration_ms=round((time.monotonic() - clock) * 1000, 3), row_count=rows, status=status, error=error,
            ).query_id

        self._con.set_progress_handler(check_time, 10_000)
        try:
            cursor = self._con.execute(sql, params)
            names = [c[0] for c in cursor.description or ()]
            rows = cursor.fetchmany(self._max_rows + 1)
        except (sqlite3.Error, sqlite3.Warning) as exc:
            message = f"stopped after {self._timeout_s} s" if timed_out else str(exc)
            # SQLite reports a refused function as a general error, so its message is checked too.
            refused = getattr(exc, "sqlite_errorcode", None) in _REFUSED or "not authorized" in message
            record("refused" if refused else "error", error=message)
            raise (QueryNotAllowedError if refused else QueryError)(f"Query {name}: {message}") from exc
        finally:
            self._con.set_progress_handler(None, 0)
        if len(rows) > self._max_rows:
            record("error", len(rows), "row limit exceeded")
            raise QueryError(f"Query {name}: more than {self._max_rows} rows")
        return [dict(zip(names, row)) for row in rows], record("ok", len(rows))
