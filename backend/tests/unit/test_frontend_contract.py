"""Static contract tests for the dependency-free frontend."""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_FRONTEND_DIR = _PROJECT_ROOT / "frontend"


class _IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del tag
        for name, value in attrs:
            if name == "id" and value is not None:
                self.ids.append(value)


def _html_ids() -> list[str]:
    parser = _IdCollector()
    parser.feed((_FRONTEND_DIR / "index.html").read_text(encoding="utf-8"))
    return parser.ids


def test_index_html_ids_are_unique() -> None:
    counts = Counter(_html_ids())
    duplicates = sorted(element_id for element_id, count in counts.items() if count > 1)
    assert duplicates == []


def test_static_dom_references_exist_in_index_html() -> None:
    app_source = (_FRONTEND_DIR / "app.js").read_text(encoding="utf-8")
    dom_reference_block = app_source.split("// ── Utilities", maxsplit=1)[0]
    referenced_ids = set(re.findall(r'document\.getElementById\("([^"]+)"\)', dom_reference_block))

    missing_ids = sorted(referenced_ids - set(_html_ids()))
    assert missing_ids == []
