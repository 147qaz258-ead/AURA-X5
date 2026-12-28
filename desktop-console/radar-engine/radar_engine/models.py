from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FetchedDocument:
    source_id: str
    url: str
    title: str
    snippet: str
    text: str
    published_at: str | None = None
    metadata: dict = field(default_factory=dict)
