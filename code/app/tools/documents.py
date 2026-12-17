"""Reads the company documents under DATA_DIR/docs, and nothing else."""
from __future__ import annotations

import re
from pathlib import Path

from app.errors import DataNotAvailableError
from app.paths import safe_identifier, safe_join

_HEADING = re.compile(r"^## ((M|RS)\d+)\.", re.MULTILINE)
CALENDAR_SECTION = "CALENDAR"


class Documents:
    def __init__(self, docs_dir: Path) -> None:
        self._root = docs_dir
        self._sections: dict[str, tuple[str, str]] = {}
        for name in ("metric_definitions", "reporting_standards"):
            text = self._read(f"{name}.md")
            starts = [(m.group(1), m.start()) for m in _HEADING.finditer(text)]
            for (code, start), (_, end) in zip(starts, [*starts[1:], ("", len(text))]):
                self._sections[code] = (name, text[start:end].split("\n*Synthetic")[0].strip())
        self._sections[CALENDAR_SECTION] = ("finance_calendar", self._read("finance_calendar.md").strip())

    def _read(self, *parts: str) -> str:
        path = safe_join(self._root, *parts)
        if not path.is_file():
            raise DataNotAvailableError(f"There is no document {'/'.join(parts)}.")
        return path.read_text(encoding="utf-8")

    def section_titles(self) -> dict[str, str]:
        return {code: text.splitlines()[0].lstrip("# ") for code, (_, text) in self._sections.items()}

    def section(self, code: str) -> tuple[str, str]:
        """(document, text) of one policy section."""
        found = self._sections.get(code.strip().upper())
        if not found:
            raise DataNotAvailableError(f"There is no policy section '{code}'. Sections: {', '.join(self._sections)}.")
        return found

    def commentary(self, region_name: str, month: str) -> tuple[str, str]:
        """(citation, text) of a regional manager's monthly note."""
        name = safe_identifier(f"{month}_{region_name.lower()}")
        return name, self._read("commentary", f"{name}.md")

    def promotion_brief(self, promo_id: str) -> str:
        return self._read("promo_briefs", f"{safe_identifier(promo_id)}.md")
