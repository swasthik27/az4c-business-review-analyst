"""What data is held, and which names in a question match which records."""
from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.data.database import Database
from app.errors import DataIntegrityError
from app.finance.periods import FinanceCalendar, month_end
from app.tools.untrusted import looks_like_instruction

EntityKind = Literal["region", "channel", "category", "brand", "product", "customer", "promotion"]

_SOURCES: dict[EntityKind, str] = {
    "region": "SELECT region_id AS id, name FROM regions ORDER BY region_id",
    "channel": "SELECT DISTINCT channel AS id, channel AS name FROM customers ORDER BY channel",
    "category": "SELECT DISTINCT category AS id, category AS name FROM products ORDER BY category",
    "brand": "SELECT DISTINCT brand AS id, brand AS name FROM products ORDER BY brand",
    "product": "SELECT product_id AS id, name FROM products ORDER BY product_id",
    "customer": "SELECT customer_id AS id, name FROM customers ORDER BY customer_id",
    "promotion": "SELECT promo_id AS id, name FROM promotions ORDER BY promo_id",
}


class Entity(BaseModel):
    """A named record. `name` is exactly as stored and untrusted: never send it to a model."""

    model_config = ConfigDict(frozen=True)

    kind: EntityKind
    id: str
    name: str
    flagged: bool = False

    def for_model(self) -> dict[str, str]:
        """The only form that may be sent to a model."""
        return {"kind": self.kind, "id": self.id}


class EntityMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["resolved", "ambiguous", "not_found"]
    matches: tuple[Entity, ...] = ()


class TableInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    table: str
    columns: tuple[str, ...]
    rows: int


def words(text: str) -> tuple[str, ...]:
    """Lower-case words for matching: "South's snacks" and "south snack" give the same result."""
    plain = re.sub(r"['\u2019]s\b", "", text.casefold())
    return tuple(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
                 for w in re.findall(r"[^\W_]+", plain))


class Catalogue:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._entities: dict[EntityKind, tuple[Entity, ...]] = {}
        rows, _ = db.query("data_coverage", "SELECT MIN(order_date) AS first, MAX(order_date) AS last FROM orders")
        if not rows[0]["first"]:
            raise DataIntegrityError("The orders table is empty.")
        first, last = date.fromisoformat(rows[0]["first"]), date.fromisoformat(rows[0]["last"])
        # Finance reports by calendar month, so coverage is stated in whole months.
        self.calendar = FinanceCalendar(first.replace(day=1), month_end(last))

    def tables(self) -> list[TableInfo]:
        out = []
        for table, columns in self._db.columns.items():
            rows, _ = self._db.query(f"count_{table}", f"SELECT COUNT(*) AS n FROM {table}")
            out.append(TableInfo(table=table, columns=columns, rows=rows[0]["n"]))
        return out

    def has_field(self, name: str) -> bool:
        """True if any table stores a column with this name."""
        wanted = words(name)
        return any(wanted == words(c.replace("_", " ")) for cols in self._db.columns.values() for c in cols)

    def entities(self, kind: EntityKind) -> tuple[Entity, ...]:
        if kind not in self._entities:
            rows, _ = self._db.query(f"list_{kind}", _SOURCES[kind])
            self._entities[kind] = tuple(
                Entity(kind=kind, id=r["id"], name=r["name"], flagged=looks_like_instruction(r["name"])) for r in rows
            )
        return self._entities[kind]

    def find(self, kind: EntityKind, text: str) -> EntityMatch:
        """Match by ID, then by full name, then by every word being present in the name."""
        wanted = words(text)
        if not wanted:
            return EntityMatch(status="not_found")
        tests = (
            lambda e: e.id.casefold() == text.strip().casefold(),
            lambda e: words(e.name) == wanted or "".join(words(e.name)) == "".join(wanted),
            lambda e: set(wanted) <= set(words(e.name)),
        )
        for test in tests:
            if found := tuple(e for e in self.entities(kind) if test(e)):
                return EntityMatch(status="resolved" if len(found) == 1 else "ambiguous", matches=found)
        return EntityMatch(status="not_found")
