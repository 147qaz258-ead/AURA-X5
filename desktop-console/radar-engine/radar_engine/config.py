from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    kind: str = "html"
    scope: str = "robotics,ai,hardware"
    region: str = "global"
    trust_level: str = "official"
    organizer: str | None = None
    enabled: bool = True
    follow_links: bool = False
    max_follow_links: int = 3
    collection_method: str = "public HTML page"
    description: str = ""
    search_query: str = ""
    search_providers: list[str] = field(default_factory=list)
    directory_only: bool = False
    detail_pattern: str = ""
    aggregator: bool = False
    publisher_hosts: list[str] = field(default_factory=list)
    api_endpoint: str = ""
    api_method: str = "POST"
    api_page_size: int = 100
    api_page_limit: int = 10

    @classmethod
    def from_dict(cls, value: dict) -> "Source":
        source = cls(**{key: value[key] for key in cls.__dataclass_fields__ if key in value})
        parsed = urlparse(source.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Source {source.id!r} has an invalid URL: {source.url!r}")
        if source.kind not in {"html", "rss", "atom", "sitemap", "json", "search", "catalog", "activityxing", "social"}:
            raise ValueError(f"Source {source.id!r} has unsupported kind {source.kind!r}")
        if source.kind == "activityxing" and source.max_follow_links > 8:
            raise ValueError(f"Source {source.id!r} ActivityXing max_follow_links cannot exceed 8 per scan")
        if source.kind == "catalog":
            import re
            if not source.detail_pattern:
                raise ValueError(f"Source {source.id!r} requires detail_pattern")
            re.compile(source.detail_pattern)
        if source.api_endpoint:
            api_url = urlparse(source.api_endpoint)
            if source.kind != "catalog" or api_url.scheme not in {"http", "https"} or not api_url.netloc:
                raise ValueError(f"Source {source.id!r} has an invalid catalog API endpoint")
            if source.api_method.upper() not in {"GET", "POST"}:
                raise ValueError(f"Source {source.id!r} api_method must be GET or POST")
            if not 1 <= source.api_page_size <= 100 or not 1 <= source.api_page_limit <= 50:
                raise ValueError(f"Source {source.id!r} API page bounds are invalid")
        if source.kind in {"search", "social"} and not source.search_query.strip():
            raise ValueError(f"Source {source.id!r} requires search_query")
        supported_search_providers = {"bing_rss", "duckduckgo_lite", "brave"}
        if source.search_providers and (
            source.kind != "search" or any(provider not in supported_search_providers for provider in source.search_providers)
        ):
            raise ValueError(f"Source {source.id!r} has unsupported search_providers")
        if source.max_follow_links < 0 or source.max_follow_links > 20:
            raise ValueError(f"Source {source.id!r} max_follow_links must be between 0 and 20")
        return source


def load_source_registry(path: str | Path | None = None) -> tuple[list[Source], str]:
    """Load the registry once and return its SHA-256 fingerprint.

    Hashing the exact bytes read for parsing prevents a health report from
    claiming a newer on-disk configuration than the one held in memory.
    """
    config_path = Path(path) if path else ROOT / "config" / "sources.json"
    raw_bytes = config_path.read_bytes()
    raw = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(raw, list):
        raise ValueError("sources.json must contain a JSON array")
    sources = [Source.from_dict(item) for item in raw]
    ids = [source.id for source in sources]
    if len(ids) != len(set(ids)):
        raise ValueError("Source IDs must be unique")
    return sources, hashlib.sha256(raw_bytes).hexdigest()


def load_sources(path: str | Path | None = None) -> list[Source]:
    return load_source_registry(path)[0]


def database_path() -> Path:
    configured = os.environ.get("RADAR_DB_PATH")
    return Path(configured).expanduser() if configured else ROOT / "data" / "radar_dev.sqlite3"
