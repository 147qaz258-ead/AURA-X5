from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

from .identity import identity_group_key, is_github_repository_url, normalize_identity_text, opportunity_identity_base_key, opportunity_identity_key
from .quality import calculate_opportunity_quality
from .opportunity_value import calculate_opportunity_value, infer_event_country

from .participation import classify_hardware_exhibition, classify_lifecycle, classify_opportunity_visibility

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    region TEXT NOT NULL,
    trust_level TEXT NOT NULL,
    organizer TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    collection_method TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    last_status TEXT NOT NULL DEFAULT 'never',
    last_scanned_at TEXT
);
CREATE TABLE IF NOT EXISTS scan_runs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    source_count INTEGER NOT NULL DEFAULT 0,
    discovery_count INTEGER NOT NULL DEFAULT 0,
    opportunity_count INTEGER NOT NULL DEFAULT 0,
    errors_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS scan_source_queue (
    scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id),
    position INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    document_count INTEGER NOT NULL DEFAULT 0,
    opportunity_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    finished_at TEXT,
    PRIMARY KEY(scan_id,source_id)
);
CREATE INDEX IF NOT EXISTS idx_scan_source_queue_status ON scan_source_queue(scan_id,status,position);
CREATE TABLE IF NOT EXISTS scan_document_queue (
    scan_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    opportunity_id TEXT,
    created_at TEXT NOT NULL,
    processed_at TEXT,
    PRIMARY KEY(scan_id,source_id,canonical_url),
    FOREIGN KEY(scan_id,source_id) REFERENCES scan_source_queue(scan_id,source_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_scan_document_queue_pending ON scan_document_queue(scan_id,source_id,status,created_at);
CREATE TABLE IF NOT EXISTS discoveries (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id),
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    snippet TEXT NOT NULL,
    body_text TEXT NOT NULL,
    published_at TEXT,
    fetched_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(source_id, canonical_url)
);
CREATE TABLE IF NOT EXISTS opportunities (
    id TEXT PRIMARY KEY,
    discovery_id TEXT NOT NULL REFERENCES discoveries(id),
    source_id TEXT NOT NULL REFERENCES sources(id),
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    category TEXT NOT NULL,
    organizer TEXT NOT NULL,
    geography TEXT NOT NULL,
    delivery_format TEXT NOT NULL,
    start_date TEXT,
    event_end_date TEXT,
    event_start_at TEXT,
    event_end_at TEXT,
    event_timezone TEXT NOT NULL DEFAULT '',
    date_precision TEXT NOT NULL DEFAULT 'unknown',
    edition TEXT NOT NULL DEFAULT '',
    track TEXT NOT NULL DEFAULT '',
    sub_event TEXT NOT NULL DEFAULT '',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    registration_url TEXT NOT NULL DEFAULT '',
    registration_url_status TEXT NOT NULL DEFAULT 'unknown',
    last_verified_at TEXT,
    registration_start TEXT,
    registration_start_overridden INTEGER NOT NULL DEFAULT 0,
    identity_key TEXT NOT NULL DEFAULT '',
    deadline TEXT,
    submission_deadline TEXT,
    result_date TEXT,
    deadline_overridden INTEGER NOT NULL DEFAULT 0,
    result_date_overridden INTEGER NOT NULL DEFAULT 0,
    deadline_status TEXT NOT NULL,
    eligibility TEXT NOT NULL,
    benefits TEXT NOT NULL,
    confidence TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    evidence_url TEXT NOT NULL,
    evidence_snippet TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'pending',
    application_status TEXT NOT NULL DEFAULT 'not_applied',
    review_note TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_snapshots (
    discovery_id TEXT NOT NULL REFERENCES discoveries(id), content_hash TEXT NOT NULL,
    title TEXT NOT NULL, snippet TEXT NOT NULL, body_text TEXT NOT NULL, published_at TEXT,
    metadata_json TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
    PRIMARY KEY(discovery_id,content_hash)
);
CREATE TABLE IF NOT EXISTS source_candidates (
    url TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL,
    first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unverified', last_checked_at TEXT,
    successful_checks INTEGER NOT NULL DEFAULT 0, verification_note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS source_candidate_evidence (
    url TEXT NOT NULL REFERENCES source_candidates(url),
    discovery_id TEXT NOT NULL REFERENCES discoveries(id),
    source_id TEXT NOT NULL REFERENCES sources(id),
    observed_at TEXT NOT NULL, PRIMARY KEY(url,discovery_id)
);
CREATE TABLE IF NOT EXISTS radar_follows (
    opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id) ON DELETE CASCADE,
    followed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edition_watch_state (
    opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id) ON DELETE CASCADE,
    next_check_at TEXT NOT NULL,
    last_checked_at TEXT,
    last_status TEXT NOT NULL DEFAULT 'waiting',
    last_result_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS edition_watch_hits (
    id TEXT PRIMARY KEY,
    opportunity_id TEXT NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    discovery_id TEXT NOT NULL REFERENCES discoveries(id),
    title TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    registration_start TEXT,
    deadline TEXT,
    submission_deadline TEXT,
    result_date TEXT,
    evidence_url TEXT NOT NULL DEFAULT '',
    evidence_snippet TEXT NOT NULL DEFAULT '',
    match_score REAL NOT NULL DEFAULT 0,
    detected_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'candidate',
    UNIQUE(opportunity_id, canonical_url)
);
CREATE INDEX IF NOT EXISTS idx_edition_watch_due ON edition_watch_state(next_check_at);
CREATE INDEX IF NOT EXISTS idx_edition_watch_hits_recent ON edition_watch_hits(detected_at DESC);
CREATE TABLE IF NOT EXISTS radar_notification_history (
    notification_key TEXT PRIMARY KEY,
    opportunity_id TEXT NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    deadline TEXT NOT NULL,
    threshold INTEGER NOT NULL,
    notified_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_opportunities_deadline ON opportunities(deadline); 
CREATE INDEX IF NOT EXISTS idx_opportunities_category ON opportunities(category);
CREATE INDEX IF NOT EXISTS idx_discoveries_fetched_at ON discoveries(fetched_at);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _known_location(value: str) -> str:
    text = (value or "").strip()
    if not text or text.lower() in {
        "地点待核实", "全球 / 地点待核实", "中国大陆（具体地点待核实）", "中国（具体赛区与2027届全国总决赛地点待核实）",
        "global", "china", "north america", "europe", "全球", "中国",
    } or "地点待核实" in text:
        return ""
    return text


def _merge_values(*values: str) -> str:
    merged: list[str] = []
    for value in values:
        for part in re.split(r"\s*/\s*|[；;，,]", value or ""):
            cleaned = _known_location(part)
            if cleaned and cleaned not in merged:
                merged.append(cleaned)
    return " / ".join(merged)


def _merge_text_values(*values: str) -> str:
    merged = list(dict.fromkeys(value.strip() for value in values if value and value.strip()))
    return "；".join(merged)[:1400]


def _merge_delivery_formats(*values: str) -> str:
    formats = {value for value in values if value in {"online", "offline", "hybrid"}}
    if "hybrid" in formats or {"online", "offline"}.issubset(formats):
        return "hybrid"
    return next(iter(formats)) if formats else "unknown"

def _shenzhen_status(event_location: str, delivery_format: str) -> str:
    if delivery_format == "online":
        return "not_applicable"
    location = _known_location(event_location)
    if "深圳" in location:
        return "yes"
    if location:
        return "no"
    return "unknown"


def _participation_fit(geography: str, delivery_format: str, category: str, participation_scope: str = "") -> str:
    region = (geography or "").strip().lower()
    scope = (participation_scope or "").strip().lower()
    format_value = (delivery_format or "unknown").strip().lower()
    combined = f"{region} {scope}"
    mainland_markers = (
        "中国大陆", "mainland china", "深圳", "珠海", "广州", "东莞", "佛山", "杭州", "南京", "苏州",
        "成都", "武汉", "合肥", "青岛", "厦门", "福州", "长沙", "郑州", "西安", "重庆", "天津",
        "北京", "上海", "哈尔滨", "沈阳", "大连", "南昌", "济南", "贵阳", "昆明", "南宁", "海口", "三亚",
    )
    non_mainland_markers = ("香港", "澳门", "台湾", "hong kong", "macau", "macao", "taiwan")
    overseas_markers = (
        "north america", "europe", "united states", "usa", "canada", "germany", "france", "united kingdom",
        "uk", "japan", "korea", "australia", "san jose", "las vegas", "hannover", "munich", "detroit",
        "tokyo", "singapore", "seoul", "london", "paris", "new york", "berlin", "amsterdam", "toronto", "sydney",
    )
    if any(marker in combined for marker in mainland_markers):
        return "mainland"
    if any(marker in region for marker in non_mainland_markers):
        return "global_online" if format_value in {"online", "hybrid"} else "non_mainland_offline" if format_value == "offline" or category in {"expo", "forum"} else "needs_verification"
    if format_value in {"online", "hybrid"}:
        return "global_online"
    if any(marker in region for marker in overseas_markers) and (format_value == "offline" or category in {"expo", "forum"}):
        return "overseas_offline"
    return "needs_verification"


def _decorate_opportunity(value: dict) -> dict:
    try:
        value["tags"] = json.loads(value.pop("tags_json", "[]") or "[]")
    except (TypeError, json.JSONDecodeError):
        value["tags"] = []
    delivery_format = value.get("delivery_format", "unknown")
    event_location = value.get("event_location") or ""
    if not event_location and delivery_format != "online":
        event_location = _known_location(value.get("geography", ""))
    if delivery_format == "online":
        event_location = ""
    value["event_location"] = event_location
    try:
        value["aliases"] = json.loads(value.pop("aliases_json", "[]") or "[]")
    except (TypeError, json.JSONDecodeError):
        value["aliases"] = []
    value.setdefault("first_seen_at", value.get("created_at"))
    value["geography"] = event_location or ("线上活动（无实体举办地）" if delivery_format == "online" else "地点待核实")
    value["shenzhen_status"] = _shenzhen_status(event_location, delivery_format)
    value["participation_fit"] = _participation_fit(
        event_location, delivery_format, value.get("category", "other"), value.get("participation_scope", "")
    )
    country = str(value.get("event_country") or "").casefold()
    participation_text = " ".join(str(value.get(key) or "") for key in ("participation_scope", "eligibility", "benefits"))
    global_access = any(term in participation_text.casefold() for term in ("全球", "全球开放", "面向全球", "worldwide", "open to all countries", "global applicants"))
    source_region = str(value.get("source_region") or "").casefold()
    if country == "overseas":
        if delivery_format in {"offline", "hybrid"}:
            value["participation_fit"] = "overseas_offline"
        elif global_access:
            value["participation_fit"] = "global_online"
        else:
            value["participation_fit"] = "overseas_restricted_online"
    elif country == "cn" or any(term in source_region for term in ("china", "中国", "mainland")):
        value["participation_fit"] = "mainland"
    elif global_access:
        value["participation_fit"] = "global_online"
    elif delivery_format in {"online", "hybrid"}:
        value["participation_fit"] = "needs_verification"
    value.setdefault("sources", [])
    value["source_count"] = int(value.get("source_count") or len(value["sources"]) or 1)
    hardware_status, hardware_evidence = classify_hardware_exhibition(value)
    value["hardware_exhibition_status"] = hardware_status
    value["hardware_exhibition_evidence"] = hardware_evidence
    value.update(calculate_opportunity_quality(value))
    value.update(calculate_opportunity_value(value))
    lifecycle_status, lifecycle_label = classify_lifecycle(value)
    value["lifecycle_status"] = lifecycle_status
    value["lifecycle_label"] = lifecycle_label
    start_date = value.get("start_date")
    try:
        value["event_status"] = "upcoming" if start_date and date.fromisoformat(start_date) >= date.today() else "past" if start_date else "unknown"
    except ValueError:
        value["event_status"] = "unknown"
    return value

def _valid_event_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _group_opportunity_rows(rows) -> list[list[dict]]:
    parents: dict[str, str] = {}

    def find(key: str) -> str:
        parents.setdefault(key, key)
        if parents[key] != key:
            parents[key] = find(parents[key])
        return parents[key]

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    indexed: list[tuple[str, dict]] = []
    for row in rows:
        value = dict(row)
        identity_token = "identity:" + str(value.get("identity_key") or value["fingerprint"])
        find(identity_token)
        source_id = str(value.get("source_id") or "")
        canonical_url = str(value.get("canonical_url") or "")
        raw_title = str(value.get("title") or "")
        title = normalize_identity_text(raw_title)
        if source_id and canonical_url and title:
            document_token = "document:" + "\x1f".join((source_id, canonical_url, title))
            union(identity_token, document_token)
        event_date = next((
            str(value.get(field) or "")[:10]
            for field in ("event_start_at", "start_date")
            if str(value.get(field) or "")[:10]
            and _valid_event_date(str(value.get(field) or "")[:10])
        ), "")
        event_title = normalize_identity_text(re.sub(r"(?<!\d)20\d{2}(?!\d)", "", raw_title))
        if event_date and len(event_title) >= 6:
            event_token = "event:" + "\x1f".join((event_date, event_title))
            union(identity_token, event_token)
        indexed.append((identity_token, value))

    groups: dict[str, list[dict]] = {}
    for token, value in indexed:
        groups.setdefault(find(token), []).append(value)
    return list(groups.values())


class RadarStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_before_v3_migration()
        self.initialize()

    def backup_before_v3_migration(self) -> Path | None:
        if not self.path.is_file() or not self.path.stat().st_size:
            return None
        with closing(sqlite3.connect(self.path, timeout=20)) as source:
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = {row[1] for row in source.execute("PRAGMA table_info(opportunities)")}
            required_columns = {
                "submission_deadline", "event_end_date", "event_start_at", "event_end_at",
                "event_timezone", "date_precision", "edition", "track", "sub_event",
                "aliases_json", "registration_url", "registration_url_status", "last_verified_at",
            }
            required_tables = {'source_candidates', 'discovery_snapshots', 'radar_follows', 'scan_source_queue', 'scan_document_queue'}
            if not tables or (required_tables <= tables and required_columns <= columns):
                return None
            target = self.path.with_name(self.path.name + '.before-v3-' + uuid.uuid4().hex[:12] + '.bak')
            try:
                with closing(sqlite3.connect(target)) as destination:
                    source.backup(destination)
                    if destination.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        raise RuntimeError('V3 migration backup integrity check failed')
            except Exception:
                target.unlink(missing_ok=True)
                raise
            return target

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        from .identity import is_github_repository_url
        connection.create_function("is_repository_resource", 1, is_github_repository_url, deterministic=True)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(opportunities)")}
            migrations = {
                "result_date": "TEXT",
                "submission_deadline": "TEXT",
                "registration_start": "TEXT",
                "registration_start_overridden": "INTEGER NOT NULL DEFAULT 0",
                "identity_key": "TEXT NOT NULL DEFAULT ''",
                "application_status": "TEXT NOT NULL DEFAULT 'not_applied'",
                "deadline_overridden": "INTEGER NOT NULL DEFAULT 0",
                "result_date_overridden": "INTEGER NOT NULL DEFAULT 0",
                "identity_base_key": "TEXT NOT NULL DEFAULT ''",
                "identity_organizer": "TEXT NOT NULL DEFAULT ''",
                "event_location": "TEXT NOT NULL DEFAULT ''",
                "participation_scope": "TEXT NOT NULL DEFAULT ''",
                "organizer_location": "TEXT NOT NULL DEFAULT ''",
                "source_region": "TEXT NOT NULL DEFAULT ''",
                "source_title": "TEXT NOT NULL DEFAULT ''",
                "event_end_date": "TEXT",
                "event_start_at": "TEXT",
                "event_end_at": "TEXT",
                "event_timezone": "TEXT NOT NULL DEFAULT ''",
                "date_precision": "TEXT NOT NULL DEFAULT 'unknown'",
                "edition": "TEXT NOT NULL DEFAULT ''",
                "track": "TEXT NOT NULL DEFAULT ''",
                "sub_event": "TEXT NOT NULL DEFAULT ''",
                "aliases_json": "TEXT NOT NULL DEFAULT '[]'",
                "registration_url": "TEXT NOT NULL DEFAULT ''",
                "registration_url_status": "TEXT NOT NULL DEFAULT 'unknown'",
                "last_verified_at": "TEXT",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    connection.execute(f"ALTER TABLE opportunities ADD COLUMN {name} {definition}")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_opportunities_identity ON opportunities(identity_key)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_opportunities_identity_base ON opportunities(identity_base_key)")
            connection.execute("""CREATE TABLE IF NOT EXISTS opportunity_sources (
                opportunity_id TEXT NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(id),
                discovery_id TEXT NOT NULL REFERENCES discoveries(id),
                canonical_url TEXT NOT NULL,
                source_title TEXT NOT NULL DEFAULT '',
                evidence_snippet TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY(opportunity_id, source_id, canonical_url)
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_opportunity_sources_opportunity ON opportunity_sources(opportunity_id)")
            connection.execute("""CREATE TABLE IF NOT EXISTS opportunity_field_evidence (
                opportunity_id TEXT NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
                discovery_id TEXT NOT NULL REFERENCES discoveries(id),
                source_id TEXT NOT NULL REFERENCES sources(id),
                field TEXT NOT NULL, value TEXT NOT NULL, quote TEXT NOT NULL,
                url TEXT NOT NULL, method TEXT NOT NULL, observed_at TEXT NOT NULL,
                PRIMARY KEY(opportunity_id, discovery_id, field, value, quote)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS source_scan_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(id),
                status TEXT NOT NULL,
                document_count INTEGER NOT NULL DEFAULT 0,
                opportunity_count INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                UNIQUE(scan_id, source_id)
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_source_scan_attempts_recent ON source_scan_attempts(source_id, finished_at DESC)")
            attempt_columns = {row[1] for row in connection.execute("PRAGMA table_info(source_scan_attempts)")}
            for column in ("executed_query", "query_region", "query_topic"):
                if column not in attempt_columns:
                    connection.execute(f"ALTER TABLE source_scan_attempts ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_attempt_region_time ON source_scan_attempts(query_region, started_at DESC)")

            schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if schema_version < 3:
                from .extractor import (
                    extract_delivery_format, extract_event_organizer, extract_geography,
                    extract_organizer_location, extract_participation_scope,
                )
                from .identity import canonical_event_title, is_generic_page_title, is_github_repository_url

                legacy_rows = connection.execute("""SELECT o.*, d.title AS discovery_title, d.snippet AS discovery_snippet,
                    d.body_text AS discovery_body, s.region AS configured_source_region
                    FROM opportunities o
                    LEFT JOIN discoveries d ON d.id=o.discovery_id
                    LEFT JOIN sources s ON s.id=o.source_id""").fetchall()
                for row in legacy_rows:
                    source_title = row["discovery_title"] or row["title"]
                    source_text = " ".join((source_title, row["discovery_snippet"] or "", row["discovery_body"] or ""))
                    canonical_title = canonical_event_title(source_title, source_text)
                    identity_title = canonical_title or row["title"]
                    event_location = extract_geography(source_text)
                    delivery_format = extract_delivery_format(source_text, event_location)
                    if delivery_format == "unknown" and event_location != "地点待核实":
                        delivery_format = "offline"
                    if delivery_format == "online":
                        event_location = ""
                    geography = event_location or ("线上活动（无实体举办地）" if delivery_format == "online" else "地点待核实")
                    identity_organizer = extract_event_organizer(source_text)
                    organizer_location = extract_organizer_location(source_text)
                    participation_scope = extract_participation_scope(source_text)
                    base_key = opportunity_identity_base_key(identity_title, source_text)
                    review_status = row["review_status"]
                    review_note = row["review_note"] or ""
                    is_repository = is_github_repository_url(row["canonical_url"])
                    is_directory = is_generic_page_title(source_title) and not canonical_title
                    if review_status == "pending" and is_repository:
                        review_status = "rejected"
                        review_note = (review_note + "；" if review_note else "") + "已归档：这是普通 GitHub 仓库条目，不是独立活动机会"
                    elif review_status == "pending" and is_directory:
                        review_status = "rejected"
                        review_note = (review_note + "；" if review_note else "") + "已归档：这是通用目录/介绍页面，不是独立活动"
                    connection.execute("""UPDATE opportunities SET title=?,source_title=?,identity_base_key=?,identity_organizer=?,
                        event_location=?,geography=?,participation_scope=?,organizer_location=?,source_region=?,delivery_format=?,
                        organizer=CASE WHEN ?<>'' THEN ? ELSE organizer END,review_status=?,review_note=?,updated_at=? WHERE id=?""",
                        (identity_title, source_title, base_key, identity_organizer, event_location, geography,
                         participation_scope, organizer_location, row["configured_source_region"] or "", delivery_format,
                         identity_organizer, identity_organizer, review_status, review_note, utc_now(), row["id"]))

                grouped_rows = connection.execute("SELECT id,identity_base_key,identity_organizer,source_id FROM opportunities").fetchall()
                identity_groups: dict[str, list[sqlite3.Row]] = {}
                for row in grouped_rows:
                    identity_groups.setdefault(row["identity_base_key"] or row["id"], []).append(row)
                for base_key, group in identity_groups.items():
                    known_organizers = {normalize_identity_text(row["identity_organizer"]) for row in group if row["identity_organizer"]}
                    if len(known_organizers) <= 1:
                        organizer = next((row["identity_organizer"] for row in group if row["identity_organizer"]), "")
                        group_key = identity_group_key(base_key, organizer)
                        connection.execute("UPDATE opportunities SET identity_key=? WHERE identity_base_key=?", (group_key, base_key))
                    else:
                        for row in group:
                            group_key = identity_group_key(base_key, row["identity_organizer"], "" if row["identity_organizer"] else f"{row['source_id']}:{row['id']}")
                            connection.execute("UPDATE opportunities SET identity_key=? WHERE id=?", (group_key, row["id"]))

                connection.execute("""INSERT OR IGNORE INTO opportunity_sources(
                    opportunity_id,source_id,discovery_id,canonical_url,source_title,evidence_snippet,first_seen_at,last_seen_at
                ) SELECT id,source_id,discovery_id,canonical_url,COALESCE(source_title,title),evidence_snippet,created_at,updated_at FROM opportunities""")
                connection.execute("PRAGMA user_version=3")
            else:
                connection.execute("""INSERT OR IGNORE INTO opportunity_sources(
                    opportunity_id,source_id,discovery_id,canonical_url,source_title,evidence_snippet,first_seen_at,last_seen_at
                ) SELECT id,source_id,discovery_id,canonical_url,COALESCE(source_title,title),evidence_snippet,created_at,updated_at FROM opportunities""")

            current_schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if current_schema_version < 4:
                from .extractor import extract_event_organizer
                organizer_rows = connection.execute("""SELECT o.id,o.identity_base_key,o.source_id,o.canonical_url,
                    d.title AS discovery_title,d.snippet AS discovery_snippet,d.body_text AS discovery_body
                    FROM opportunities o LEFT JOIN discoveries d ON d.id=o.discovery_id""").fetchall()
                for row in organizer_rows:
                    source_text = " ".join((row["discovery_title"] or "", row["discovery_snippet"] or "", row["discovery_body"] or ""))
                    organizer = extract_event_organizer(source_text)
                    connection.execute("UPDATE opportunities SET identity_organizer=? WHERE id=?", (organizer, row["id"]))

                grouped_rows = connection.execute("SELECT id,identity_base_key,identity_organizer,source_id,canonical_url FROM opportunities").fetchall()
                identity_groups: dict[str, list[sqlite3.Row]] = {}
                for row in grouped_rows:
                    identity_groups.setdefault(row["identity_base_key"] or row["id"], []).append(row)
                for base_key, group in identity_groups.items():
                    known_organizers = {normalize_identity_text(row["identity_organizer"]) for row in group if row["identity_organizer"]}
                    if len(known_organizers) <= 1:
                        organizer = next((row["identity_organizer"] for row in group if row["identity_organizer"]), "")
                        group_key = identity_group_key(base_key, organizer)
                        connection.execute("UPDATE opportunities SET identity_key=? WHERE identity_base_key=?", (group_key, base_key))
                    else:
                        for row in group:
                            group_key = identity_group_key(base_key, row["identity_organizer"], "" if row["identity_organizer"] else f"{row['source_id']}:{row['canonical_url']}")
                            connection.execute("UPDATE opportunities SET identity_key=? WHERE id=?", (group_key, row["id"]))
                connection.execute("PRAGMA user_version=4")

            # Preserve raw discoveries, evidence and IDs. Archive only untracked, unmodified repository imports.
            connection.execute("""UPDATE opportunities
                SET review_status='rejected',
                    review_note=CASE WHEN review_note='' THEN '自动归档：普通代码仓库，不是活动机会'
                        ELSE review_note || '；自动归档：普通代码仓库，不是活动机会' END
                WHERE (source_id='github-robotics-topics' OR is_repository_resource(canonical_url))
                  AND review_status='pending' AND application_status='not_applied'
                  AND deadline_overridden=0 AND registration_start_overridden=0 AND result_date_overridden=0
                  AND id NOT IN (SELECT opportunity_id FROM radar_follows)""")
            if current_schema_version < 5:
                connection.execute("PRAGMA user_version=5")

            # Remove the legacy GitHub repository import completely. The source stays
            # disabled in the registry so ordinary repositories cannot re-enter the radar.
            if current_schema_version < 6:
                repository_rows = connection.execute("""SELECT o.id,o.discovery_id,o.source_id
                    FROM opportunities o
                    WHERE (o.source_id='github-robotics-topics' OR is_repository_resource(o.canonical_url))
                      AND o.application_status='not_applied'
                      AND o.review_status='rejected'
                      AND o.deadline_overridden=0 AND o.registration_start_overridden=0 AND o.result_date_overridden=0
                      AND o.id NOT IN (SELECT opportunity_id FROM radar_follows)
                      AND o.id NOT IN (SELECT opportunity_id FROM edition_watch_state)
                      AND NOT EXISTS (SELECT 1 FROM opportunity_sources os
                                      WHERE os.opportunity_id=o.id AND os.source_id<>o.source_id)""").fetchall()
                repository_ids = [row["id"] for row in repository_rows]
                repository_discovery_ids = {row["discovery_id"] for row in repository_rows}
                if repository_ids:
                    placeholders = ",".join("?" for _ in repository_ids)
                    connection.execute(f"DELETE FROM opportunities WHERE id IN ({placeholders})", repository_ids)
                legacy_discoveries = [row["id"] for row in connection.execute(
                    "SELECT id FROM discoveries WHERE source_id='github-robotics-topics'")]
                repository_discovery_ids.update(legacy_discoveries)
                if repository_discovery_ids:
                    discovery_placeholders = ",".join("?" for _ in repository_discovery_ids)
                    discovery_values = list(repository_discovery_ids)
                    connection.execute(f"DELETE FROM source_candidate_evidence WHERE discovery_id IN ({discovery_placeholders})", discovery_values)
                    connection.execute(f"DELETE FROM discovery_snapshots WHERE discovery_id IN ({discovery_placeholders})", discovery_values)
                    connection.execute(f"DELETE FROM opportunity_field_evidence WHERE discovery_id IN ({discovery_placeholders})", discovery_values)
                    connection.execute(f"DELETE FROM edition_watch_hits WHERE discovery_id IN ({discovery_placeholders})", discovery_values)
                    connection.execute(f"DELETE FROM discoveries WHERE id IN ({discovery_placeholders}) AND NOT EXISTS (SELECT 1 FROM opportunities o WHERE o.discovery_id=discoveries.id) AND NOT EXISTS (SELECT 1 FROM opportunity_sources os WHERE os.discovery_id=discoveries.id)", discovery_values)
                connection.execute("PRAGMA user_version=6")

    def upsert_source(self, source) -> None:
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO sources(id,name,url,kind,scope,region,trust_level,organizer,enabled,collection_method,description)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name,url=excluded.url,kind=excluded.kind,
                   scope=excluded.scope,region=excluded.region,trust_level=excluded.trust_level,
                   organizer=excluded.organizer,enabled=excluded.enabled,
                   collection_method=excluded.collection_method,description=excluded.description""",
                (source.id, source.name, source.url, source.kind, source.scope, source.region,
                 source.trust_level, source.organizer, int(source.enabled), source.collection_method, source.description),
            )

    def list_sources(self) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM sources ORDER BY trust_level,name").fetchall()
        return [dict(row) for row in rows]

    def diagnostics(self, stale_after_minutes: int = 720) -> dict:
        """Summarize source health and crawl yield without mutating source or event data."""
        now = datetime.now(timezone.utc)
        stale_after_minutes = max(60, min(int(stale_after_minutes), 20160))
        sources = self.list_sources()
        scans = self.list_scans(20)
        latest = next(
            (scan for scan in scans if int(scan.get("source_count") or 0) > 0 and scan.get("status") != "skipped"),
            None,
        )

        with self.connect() as connection:
            discovery_rows = connection.execute(
                "SELECT source_id,COUNT(*) AS item_count FROM discoveries GROUP BY source_id"
            ).fetchall()
            opportunity_rows = connection.execute(
                """SELECT os.source_id,COUNT(DISTINCT o.identity_key) AS item_count
                   FROM opportunity_sources os JOIN opportunities o ON o.id=os.opportunity_id
                   GROUP BY os.source_id"""
            ).fetchall()
            catalog_rows = connection.execute(
                """SELECT source_id,COUNT(*) AS item_count FROM discoveries
                   WHERE COALESCE(json_extract(metadata_json,'$.catalog_candidate'),0)=1
                   AND COALESCE(json_extract(metadata_json,'$.catalog_resolved'),0)=0
                   GROUP BY source_id"""
            ).fetchall()
            total_discoveries = int(connection.execute("SELECT COUNT(*) FROM discoveries").fetchone()[0])
            unique_opportunities = int(connection.execute(
                "SELECT COUNT(DISTINCT identity_key) FROM opportunities"
            ).fetchone()[0])
            attempt_rows = connection.execute(
                """SELECT source_id,status,finished_at,error FROM source_scan_attempts
                   ORDER BY finished_at DESC,id DESC"""
            ).fetchall()
        recent_attempts: dict[str, list[dict]] = {}
        for row in attempt_rows:
            source_id = str(row["source_id"])
            bucket = recent_attempts.setdefault(source_id, [])
            if len(bucket) < 10:
                bucket.append(dict(row))
        unresolved_catalog_leads = len(self.list_catalog_leads(limit=500))
        unique_opportunities = len(self.list_opportunities(limit=5000))

        discovery_counts = {row["source_id"]: int(row["item_count"]) for row in discovery_rows}
        opportunity_counts = {row["source_id"]: int(row["item_count"]) for row in opportunity_rows}
        catalog_counts = {row["source_id"]: int(row["item_count"]) for row in catalog_rows}

        latest_errors = (latest or {}).get("errors") or []
        error_by_source: dict[str, str] = {}
        source_names = {source["id"]: source["name"] for source in sources}
        normalized_errors = []
        for error in latest_errors:
            source_id = str(error.get("source_id") or "")
            message = str(error.get("error") or "来源访问失败")[:600]
            if source_id:
                error_by_source[source_id] = message
            normalized_errors.append({
                "source_id": source_id,
                "source": str(error.get("source") or source_names.get(source_id) or "系统"),
                "error": message,
                "url": str(error.get("url") or ""),
            })

        source_details = []
        for source in sources:
            enabled = bool(source.get("enabled"))
            last_scanned_at = source.get("last_scanned_at") or ""
            last_status = str(source.get("last_status") or "never")
            if not enabled:
                health_status = "disabled"
            elif last_status == "blocked_or_failed":
                health_status = "failed"
            elif not last_scanned_at:
                health_status = "never_scanned"
            else:
                try:
                    scanned_at = datetime.fromisoformat(str(last_scanned_at).replace("Z", "+00:00"))
                    if scanned_at.tzinfo is None:
                        scanned_at = scanned_at.replace(tzinfo=timezone.utc)
                    age_minutes = (now - scanned_at.astimezone(timezone.utc)).total_seconds() / 60
                    health_status = "stale" if age_minutes > stale_after_minutes else "healthy"
                except (TypeError, ValueError):
                    health_status = "stale"

            source_id = str(source["id"])
            attempts = recent_attempts.get(source_id, [])
            success_count = sum(attempt.get("status") in {"ok", "no_results"} for attempt in attempts)
            success_rate = round(success_count * 100 / len(attempts)) if attempts else None
            last_success_at = next((attempt.get("finished_at") for attempt in attempts if attempt.get("status") == "ok"), None)
            if enabled and health_status == "healthy" and len(attempts) >= 5 and success_rate is not None and success_rate < 70:
                health_status = "degraded"
            source_details.append({
                "id": source_id,
                "name": str(source.get("name") or source_id),
                "kind": str(source.get("kind") or "unknown"),
                "region": str(source.get("region") or "unknown"),
                "trust_level": str(source.get("trust_level") or "unknown"),
                "enabled": enabled,
                "status": health_status,
                "last_status": last_status,
                "last_scanned_at": last_scanned_at or None,
                "last_error": error_by_source.get(source_id) or (
                    "最近一次访问受限或失败" if health_status == "failed" else ""
                ),
                "recent_attempts": len(attempts),
                "recent_success_rate": success_rate,
                "last_success_at": last_success_at,
                "discovery_count": discovery_counts.get(source_id, 0),
                "opportunity_count": opportunity_counts.get(source_id, 0),
                "catalog_lead_count": catalog_counts.get(source_id, 0),
            })

        priority = {"failed": 0, "never_scanned": 1, "stale": 2, "degraded": 3}
        attention_sources = sorted(
            (source for source in source_details if source["status"] in priority),
            key=lambda source: (priority[source["status"]], -source["discovery_count"], source["name"]),
        )
        top_sources = sorted(
            (source for source in source_details if source["enabled"]),
            key=lambda source: (-source["opportunity_count"], -source["discovery_count"], source["name"]),
        )[:10]

        def grouped_count(field: str) -> dict[str, int]:
            counts: dict[str, int] = {}
            for source in sources:
                key = str(source.get(field) or "unknown")
                counts[key] = counts.get(key, 0) + (1 if source.get("enabled") else 0)
            return dict(sorted(counts.items()))

        enabled_sources = [source for source in source_details if source["enabled"]]
        summary = {
            "total_sources": len(source_details),
            "enabled_sources": len(enabled_sources),
            "disabled_sources": len(source_details) - len(enabled_sources),
            "healthy_sources": sum(source["status"] == "healthy" for source in enabled_sources),
            "failed_sources": sum(source["status"] == "failed" for source in enabled_sources),
            "stale_sources": sum(source["status"] == "stale" for source in enabled_sources),
            "never_scanned_sources": sum(source["status"] == "never_scanned" for source in enabled_sources),
            "degraded_sources": sum(source["status"] == "degraded" for source in enabled_sources),
            "total_discoveries": total_discoveries,
            "unique_opportunities": unique_opportunities,
            "unresolved_catalog_leads": unresolved_catalog_leads,
        }
        latest_scan = None
        if latest:
            latest_scan = {
                "id": latest.get("id", ""),
                "status": latest.get("status", "unknown"),
                "started_at": latest.get("started_at"),
                "finished_at": latest.get("finished_at"),
                "source_count": int(latest.get("source_count") or 0),
                "discovery_count": int(latest.get("discovery_count") or 0),
                "opportunity_count": int(latest.get("opportunity_count") or 0),
                "error_count": len(normalized_errors),
                "errors": normalized_errors[:30],
            }

        return {
            "generated_at": now.isoformat(timespec="seconds"),
            "stale_after_minutes": stale_after_minutes,
            "summary": summary,
            "sources_by_kind": grouped_count("kind"),
            "sources_by_region": grouped_count("region"),
            "sources_by_trust_level": grouped_count("trust_level"),
            "latest_scan": latest_scan,
            "attention_sources": attention_sources[:100],
            "top_sources": top_sources,
        }

    def create_scan(self, source_count: int, source_ids: list[str] | None = None) -> str:
        scan_id = str(uuid.uuid4())
        ids = list(dict.fromkeys(source_ids or []))
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO scan_runs(id,status,started_at,source_count) VALUES(?,?,?,?)",
                (scan_id, "queued", utc_now(), len(ids) if source_ids is not None else source_count),
            )
            for position, source_id in enumerate(ids):
                connection.execute(
                    "INSERT INTO scan_source_queue(scan_id,source_id,position,status) VALUES(?,?,?,'pending')",
                    (scan_id, source_id, position),
                )
        return scan_id

    def prepare_scan_queue(self, scan_id: str, source_ids: list[str]) -> None:
        ids = list(dict.fromkeys(source_ids))
        with self.connect() as connection:
            existing = connection.execute(
                "SELECT 1 FROM scan_source_queue WHERE scan_id=? LIMIT 1", (scan_id,)
            ).fetchone()
            if existing:
                return
            for position, source_id in enumerate(ids):
                connection.execute(
                    "INSERT OR IGNORE INTO scan_source_queue(scan_id,source_id,position,status) VALUES(?,?,?,'pending')",
                    (scan_id, source_id, position),
                )

    def list_scan_queue(self, scan_id: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM scan_source_queue WHERE scan_id=? ORDER BY position,source_id", (scan_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_scan_source(self, scan_id: str, source_id: str, status: str,
                         document_count: int = 0, opportunity_count: int = 0, error: str = "") -> None:
        if status not in {"pending", "running", "done"}:
            raise ValueError(f"Unsupported scan queue status: {status}")
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """UPDATE scan_source_queue SET status=?,document_count=?,opportunity_count=?,error=?,
                   started_at=CASE WHEN ?='running' THEN COALESCE(started_at,?) ELSE started_at END,
                   finished_at=CASE WHEN ?='done' THEN ? ELSE NULL END
                   WHERE scan_id=? AND source_id=?""",
                (status, document_count, opportunity_count, error[:1200], status, now, status, now, scan_id, source_id),
            )

    def has_scan_documents(self, scan_id: str, source_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM scan_document_queue WHERE scan_id=? AND source_id=? LIMIT 1",
                (scan_id, source_id),
            ).fetchone() is not None

    def stage_scan_documents(self, scan_id: str, source_id: str, documents: list) -> int:
        from dataclasses import asdict
        now = utc_now()
        with self.connect() as connection:
            connection.executemany(
                """INSERT OR IGNORE INTO scan_document_queue(
                    scan_id,source_id,canonical_url,payload_json,status,created_at
                ) VALUES(?,?,?,?, 'pending', ?)""",
                [(scan_id, source_id, document.url,
                  json.dumps(asdict(document), ensure_ascii=False, sort_keys=True), now)
                 for document in documents],
            )
            return int(connection.execute(
                "SELECT COUNT(*) FROM scan_document_queue WHERE scan_id=? AND source_id=?",
                (scan_id, source_id),
            ).fetchone()[0])

    def pending_scan_documents(self, scan_id: str, source_id: str, limit: int = 40) -> list:
        from .models import FetchedDocument
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT payload_json FROM scan_document_queue
                   WHERE scan_id=? AND source_id=? AND status='pending'
                   ORDER BY rowid LIMIT ?""", 
                (scan_id, source_id, max(1, min(limit, 200))),
            ).fetchall()
        return [FetchedDocument(**json.loads(row["payload_json"])) for row in rows]

    def complete_scan_documents(self, scan_id: str, source_id: str, results: dict[str, str | None]) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.executemany(
                """UPDATE scan_document_queue SET status='processed',opportunity_id=?,processed_at=?,payload_json='{}'
                   WHERE scan_id=? AND source_id=? AND canonical_url=? AND status='pending'""", 
                [(opportunity_id, now, scan_id, source_id, url) for url, opportunity_id in results.items()],
            )

    def scan_document_progress(self, scan_id: str, source_id: str) -> dict:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status='processed' THEN 1 ELSE 0 END) AS processed,
                   SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending,
                   COUNT(DISTINCT opportunity_id) AS opportunities
                   FROM scan_document_queue WHERE scan_id=? AND source_id=?""",
                (scan_id, source_id),
            ).fetchone()
        return {key: int(row[key] or 0) for key in ("total", "processed", "pending", "opportunities")}

    def scan_queue_totals(self, scan_id: str) -> dict:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT COUNT(*) AS source_count,
                   COALESCE(SUM(document_count),0) AS discovery_count,
                   COALESCE(SUM(opportunity_count),0) AS opportunity_count,
                   SUM(CASE WHEN status IN ('pending','running') THEN 1 ELSE 0 END) AS pending_count
                   FROM scan_source_queue WHERE scan_id=?""",
                (scan_id,),
            ).fetchone()
        return dict(row) if row else {"source_count": 0, "discovery_count": 0, "opportunity_count": 0, "pending_count": 0}

    def scan_queue_errors(self, scan_id: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT q.source_id,s.name AS source,q.error FROM scan_source_queue q
                   LEFT JOIN sources s ON s.id=q.source_id
                   WHERE q.scan_id=? AND q.error<>'' ORDER BY q.position""",
                (scan_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_resumable_scans(self, limit: int = 5) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT r.id FROM scan_runs r
                   WHERE r.status='queued' AND EXISTS(
                     SELECT 1 FROM scan_source_queue q WHERE q.scan_id=r.id
                   ) ORDER BY r.started_at LIMIT ?""",
                (max(1, min(limit, 20)),),
            ).fetchall()
        return [row["id"] for row in rows]

    def mark_scan_running(self, scan_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE scan_runs SET status='running',finished_at=NULL WHERE id=?", (scan_id,)
            )

    def finish_scan(self, scan_id: str, status: str, discoveries: int, opportunities: int, errors: list[dict]) -> None:
        with self.connect() as connection:
            connection.execute(
                """UPDATE scan_runs SET status=?,finished_at=?,discovery_count=?,opportunity_count=?,errors_json=?
                   WHERE id=?""",
                (status, utc_now(), discoveries, opportunities, json.dumps(errors, ensure_ascii=False), scan_id),
            )
            connection.execute(
                "DELETE FROM source_scan_attempts WHERE julianday(finished_at) < julianday('now','-90 days')"
            )

    def get_scan(self, scan_id: str) -> dict | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
        if not row:
            return None
        value = dict(row)
        value["errors"] = json.loads(value.pop("errors_json"))
        return value

    def list_scans(self, limit: int = 20) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
        result = []
        for row in rows:
            value = dict(row)
            value["errors"] = json.loads(value.pop("errors_json"))
            result.append(value)
        return result

    def recover_interrupted_scans(self) -> list[str]:
        resumed = []
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id FROM scan_runs WHERE status IN ('queued','running')"
            ).fetchall()
            for row in rows:
                scan_id = row["id"]
                has_queue = connection.execute(
                    "SELECT 1 FROM scan_source_queue WHERE scan_id=? LIMIT 1", (scan_id,)
                ).fetchone()
                if has_queue:
                    connection.execute(
                        "UPDATE scan_source_queue SET status='pending',finished_at=NULL WHERE scan_id=? AND status='running'",
                        (scan_id,),
                    )
                    connection.execute(
                        "UPDATE scan_runs SET status='queued',finished_at=NULL,errors_json='[]' WHERE id=?",
                        (scan_id,),
                    )
                    resumed.append(scan_id)
                else:
                    errors = json.dumps(
                        [{"source_id": "", "source": "service",
                          "error": "Radar service restarted before scan completion; legacy scan has no resumable source queue."}],
                        ensure_ascii=False,
                    )
                    connection.execute(
                        "UPDATE scan_runs SET status='interrupted',finished_at=?,errors_json=? WHERE id=?",
                        (utc_now(), errors, scan_id),
                    )
        return resumed

    def record_source_attempt(
        self,
        scan_id: str,
        source_id: str,
        status: str,
        document_count: int = 0,
        opportunity_count: int = 0,
        error_count: int = 0,
        duration_ms: int = 0,
        error: str = "",
        started_at: str | None = None,
        *, executed_query: str = "", query_region: str = "", query_topic: str = "",
    ) -> None:
        finished_at = utc_now()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO source_scan_attempts(
                    scan_id,source_id,status,document_count,opportunity_count,error_count,
                    duration_ms,error,started_at,finished_at,executed_query,query_region,query_topic
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(scan_id,source_id) DO UPDATE SET
                    status=excluded.status,document_count=excluded.document_count,
                    opportunity_count=excluded.opportunity_count,error_count=excluded.error_count,
                    duration_ms=excluded.duration_ms,error=excluded.error,
                    started_at=excluded.started_at,finished_at=excluded.finished_at,
                    executed_query=excluded.executed_query,query_region=excluded.query_region,query_topic=excluded.query_topic""",
                (scan_id, source_id, status, max(0, int(document_count)), max(0, int(opportunity_count)),
                 max(0, int(error_count)), max(0, int(duration_ms)), (error or "")[:1200],
                 started_at or finished_at, finished_at, executed_query[:2000], query_region, query_topic),
            )

    def list_coverage_attempts(self, since: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT source_id,status,document_count,opportunity_count,error_count,
                   started_at,finished_at,executed_query,query_region,query_topic
                   FROM source_scan_attempts WHERE started_at>=? AND executed_query<>''
                   ORDER BY started_at DESC""", (since,)).fetchall()
        return [dict(row) for row in rows]

    def update_source_status(self, source_id: str, status: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE sources SET last_status=?,last_scanned_at=? WHERE id=?",
                (status, utc_now(), source_id),
            )

    def upsert_discovery(self, document) -> str:
        discovery_id = str(uuid.uuid4())
        now = utc_now()
        content_hash = hashlib.sha256(json.dumps([document.title,document.snippet,document.text,document.published_at],ensure_ascii=False).encode()).hexdigest()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO discoveries(id,source_id,canonical_url,title,snippet,body_text,published_at,
                   fetched_at,content_hash,metadata_json) VALUES(?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(source_id,canonical_url) DO UPDATE SET title=excluded.title,
                   snippet=excluded.snippet,body_text=excluded.body_text,published_at=excluded.published_at,
                   fetched_at=excluded.fetched_at,content_hash=excluded.content_hash,metadata_json=excluded.metadata_json""",
                (discovery_id, document.source_id, document.url, document.title, document.snippet,
                 document.text, document.published_at, now, content_hash,
                 json.dumps(document.metadata, ensure_ascii=False)),
            )
            row = connection.execute(
                "SELECT id FROM discoveries WHERE source_id=? AND canonical_url=?",
                (document.source_id, document.url),
            ).fetchone()
            connection.execute("""INSERT INTO discovery_snapshots(discovery_id,content_hash,title,snippet,body_text,published_at,metadata_json,first_seen_at,last_seen_at)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(discovery_id,content_hash) DO UPDATE SET last_seen_at=excluded.last_seen_at""",
                (row["id"],content_hash,document.title,document.snippet,document.text,document.published_at,json.dumps(document.metadata,ensure_ascii=False),now,now))
        return row["id"]

    def upsert_opportunity(self, discovery_id: str, source_id: str, url: str, candidate: dict) -> str:
        now = utc_now()
        title = candidate.get("title", "未命名机会")
        source_title = candidate.get("source_title") or title
        source_text = " ".join((source_title, candidate.get("summary", ""), candidate.get("evidence_snippet", "")))
        base_key = candidate.get("identity_base_key") or opportunity_identity_base_key(title, source_text)
        identity_organizer = candidate.get("identity_organizer", "") or ""
        candidate_location = candidate.get("event_location") or candidate.get("geography", "")
        candidate_format = candidate.get("delivery_format", "unknown")
        with self.connect() as connection:
            matches = connection.execute("SELECT * FROM opportunities WHERE identity_base_key=? OR identity_key=?", (base_key, candidate.get("identity_key", ""))).fetchall()
            groups: dict[str, list[sqlite3.Row]] = {}
            for row in matches:
                groups.setdefault(row["identity_key"] or row["id"], []).append(row)

            matching_key = None
            normalized_organizer = normalize_identity_text(identity_organizer)
            if normalized_organizer:
                exact_groups = [key for key, rows in groups.items() if normalized_organizer in {normalize_identity_text(row["identity_organizer"]) for row in rows if row["identity_organizer"]}]
                unowned_groups = [key for key, rows in groups.items() if not any(row["identity_organizer"] for row in rows)]
                if exact_groups:
                    matching_key = exact_groups[0]
                elif len(groups) == 1 and len(unowned_groups) == 1:
                    matching_key = unowned_groups[0]
            elif len(groups) == 1:
                matching_key = next(iter(groups))

            # Cross-platform aliases are a fallback only when the normal title identity
            # found no group. Require the same normalized organizer and edition/year.
            if not matching_key and not groups and normalized_organizer:
                alias_keys = {normalize_identity_text(str(item)) for item in candidate.get("aliases", [])
                              if len(normalize_identity_text(str(item))) >= 6}
                if alias_keys:
                    alias_groups = {}
                    for row in connection.execute("SELECT * FROM opportunities WHERE identity_organizer<>''"):
                        if normalize_identity_text(row["identity_organizer"]) != normalized_organizer:
                            continue
                        old_edition = row["edition"] or ""
                        new_edition = candidate.get("edition") or ""
                        if old_edition and new_edition and old_edition != new_edition:
                            continue
                        old_year = (row["start_date"] or "")[:4] or (re.search(r"20\d{2}", old_edition).group(0) if re.search(r"20\\d{2}", old_edition) else "")
                        new_year = (candidate.get("start_date") or "")[:4] or (re.search(r"20\d{2}", new_edition).group(0) if re.search(r"20\\d{2}", new_edition) else "")
                        if old_year and new_year and old_year != new_year:
                            continue
                        try:
                            old_aliases = json.loads(row["aliases_json"] or "[]")
                        except (TypeError, json.JSONDecodeError):
                            old_aliases = []
                        old_aliases.extend((row["title"], row["source_title"]))
                        existing_keys = {normalize_identity_text(str(item)) for item in old_aliases
                                          if len(normalize_identity_text(str(item))) >= 6}
                        if alias_keys & existing_keys:
                            alias_groups.setdefault(row["identity_key"] or row["id"], []).append(row)
                    if len(alias_groups) == 1:
                        matching_key, alias_rows = next(iter(alias_groups.items()))
                        groups[matching_key] = alias_rows

            if matching_key:
                group_rows = groups[matching_key]
                status_priority = {"accepted": 4, "applied_pending": 3, "rejected": 2, "not_applied": 1}
                review_priority = {"accepted": 2, "rejected": 1, "pending": 0}
                group_rows = sorted(group_rows, key=lambda row: (status_priority.get(row["application_status"], 0), review_priority.get(row["review_status"], 0), row["updated_at"]), reverse=True)
                primary = group_rows[0]
                opportunity_id = primary["id"]
                group_key = matching_key
                if identity_organizer and not any(row["identity_organizer"] for row in group_rows):
                    group_key = identity_group_key(base_key, identity_organizer)
                    connection.execute("UPDATE opportunities SET identity_key=?,identity_organizer=? WHERE identity_key=?", (group_key, identity_organizer, matching_key))

                event_location = _merge_values(primary["event_location"], candidate_location)
                delivery_format = _merge_delivery_formats(primary["delivery_format"], candidate_format)
                if delivery_format == "online":
                    event_location = ""
                geography = event_location or ("线上活动（无实体举办地）" if delivery_format == "online" else "地点待核实")
                registration_start = primary["registration_start"]
                if not primary["registration_start_overridden"]:
                    dates = [value for value in (registration_start, candidate.get("registration_start")) if value]
                    registration_start = min(dates) if dates else None
                deadline = primary["deadline"]
                if not primary["deadline_overridden"]:
                    dates = [value for value in (deadline, candidate.get("deadline")) if value]
                    deadline = max(dates) if dates else None
                result_date = primary["result_date"]
                if not primary["result_date_overridden"]:
                    dates = [value for value in (result_date, candidate.get("result_date")) if value]
                    result_date = max(dates) if dates else None
                deadline_status = "unknown" if not deadline else "open" if deadline >= date.today().isoformat() else "closed"
                existing_tags = json.loads(primary["tags_json"] or "[]")
                tags = sorted(set(existing_tags + candidate.get("tags", [])))
                evidence_snippet = _merge_text_values(primary["evidence_snippet"], candidate.get("evidence_snippet", ""))
                summary = max((primary["summary"], candidate.get("summary", "")), key=len)
                participation_scope = _merge_values(primary["participation_scope"], candidate.get("participation_scope", ""))
                organizer_location = _merge_values(primary["organizer_location"], candidate.get("organizer_location", ""))
                organizer = identity_organizer or primary["organizer"] or candidate.get("organizer", "")
                category = primary["category"] if primary["category"] != "other" else candidate.get("category", "other")
                confidence = "high" if primary["confidence"] == "high" or candidate.get("confidence") == "high" else candidate.get("confidence", primary["confidence"])
                eligibility = max((primary["eligibility"], candidate.get("eligibility", "")), key=len)
                benefits = max((primary["benefits"], candidate.get("benefits", "")), key=len)
                source_region = _merge_text_values(primary["source_region"], candidate.get("source_region", ""))
                connection.execute("""UPDATE opportunities SET title=?,summary=?,category=?,organizer=?,geography=?,event_location=?,
                    delivery_format=?,registration_start=?,deadline=?,result_date=?,deadline_status=?,eligibility=?,benefits=?,confidence=?,
                    tags_json=?,evidence_snippet=?,identity_base_key=?,identity_organizer=?,participation_scope=?,organizer_location=?,
                    source_region=?,updated_at=? WHERE id=?""",
                    (title if len(title) >= len(primary["title"]) else primary["title"], summary, category, organizer, geography, event_location,
                     delivery_format, registration_start, deadline, result_date, deadline_status, eligibility, benefits, confidence,
                     json.dumps(tags, ensure_ascii=False), evidence_snippet, base_key, identity_organizer or primary["identity_organizer"],
                     participation_scope, organizer_location, source_region, now, opportunity_id))
            else:
                if is_github_repository_url(url):
                    return ""
                source_row = connection.execute("SELECT trust_level FROM sources WHERE id=?", (source_id,)).fetchone()
                candidate_value = {
                    **candidate,
                    "canonical_url": url,
                    "event_location": candidate_location,
                    "delivery_format": candidate_format,
                    "source_trust_level": source_row["trust_level"] if source_row else "platform",
                }
                visibility_status, _ = classify_opportunity_visibility(candidate_value)
                aggregator_source = source_id.startswith("agg-") or source_id in {"hackathon-com-public-index", "modelscope-events"}
                if aggregator_source and visibility_status == "historical" and calculate_opportunity_value(candidate_value)["value_score"] < 45:
                    return ""
                opportunity_id = str(uuid.uuid4())

                if identity_organizer:
                    group_key = identity_group_key(base_key, identity_organizer)
                elif groups:
                    group_key = identity_group_key(base_key, "", f"{source_id}:{url}")
                else:
                    group_key = base_key
                delivery_format = candidate_format
                event_location = _known_location(candidate_location)
                if delivery_format == "online":
                    event_location = ""
                geography = event_location or ("线上活动（无实体举办地）" if delivery_format == "online" else "地点待核实")
                connection.execute("""INSERT INTO opportunities(
                    id,discovery_id,source_id,canonical_url,title,summary,category,organizer,geography,delivery_format,start_date,
                    registration_start,identity_key,deadline,result_date,deadline_status,eligibility,benefits,confidence,tags_json,
                    evidence_url,evidence_snippet,review_status,fingerprint,created_at,updated_at,identity_base_key,identity_organizer,
                    event_location,participation_scope,organizer_location,source_region,source_title
                ) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (opportunity_id, discovery_id, source_id, url, title, candidate.get("summary", ""), candidate.get("category", "other"),
                     candidate.get("organizer", ""), geography, delivery_format, candidate.get("registration_start"), group_key,
                     candidate.get("deadline"), candidate.get("result_date"), candidate.get("deadline_status", "unknown"),
                     candidate.get("eligibility", ""), candidate.get("benefits", ""), candidate.get("confidence", "medium"),
                     json.dumps(candidate.get("tags", []), ensure_ascii=False), candidate.get("evidence_url", url),
                     candidate.get("evidence_snippet", ""), candidate.get("review_status", "pending"), str(uuid.uuid4()), now, now,
                     base_key, identity_organizer, event_location, candidate.get("participation_scope", ""),
                     candidate.get("organizer_location", ""), candidate.get("source_region", ""), source_title))

            # Keep work submission separate from registration and preserve existing rows.
            if candidate.get("submission_deadline"):
                connection.execute("""UPDATE opportunities SET submission_deadline=?
                    WHERE id=? AND (submission_deadline IS NULL OR submission_deadline<?)""",
                    (candidate["submission_deadline"], opportunity_id, candidate["submission_deadline"]))
            connection.execute("""INSERT INTO opportunity_sources(
                opportunity_id,source_id,discovery_id,canonical_url,source_title,evidence_snippet,first_seen_at,last_seen_at
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(opportunity_id,source_id,canonical_url) DO UPDATE SET
                discovery_id=excluded.discovery_id,source_title=excluded.source_title,
                evidence_snippet=CASE WHEN length(excluded.evidence_snippet)>length(opportunity_sources.evidence_snippet) THEN excluded.evidence_snippet ELSE opportunity_sources.evidence_snippet END,
                last_seen_at=excluded.last_seen_at""",
                (opportunity_id, source_id, discovery_id, url, source_title, candidate.get("evidence_snippet", ""), now, now))
            # Keep the latest extraction for this document; blocked fetches never reach here.
            if "field_evidence" in candidate:
                connection.execute("DELETE FROM opportunity_field_evidence WHERE opportunity_id=? AND discovery_id=?", (opportunity_id, discovery_id))
                for evidence in candidate["field_evidence"]:
                    connection.execute("""INSERT OR IGNORE INTO opportunity_field_evidence
                        (opportunity_id,discovery_id,source_id,field,value,quote,url,method,observed_at)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                        (opportunity_id, discovery_id, source_id, evidence["field"], str(evidence["value"]),
                         evidence["quote"], evidence["url"], evidence["method"], now))
        # Enrich the entity without overwriting user-managed review/application state.
        with self.connect() as connection:
            existing = connection.execute("SELECT aliases_json FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
            try:
                aliases = json.loads(existing["aliases_json"] or "[]") if existing else []
            except (TypeError, json.JSONDecodeError):
                aliases = []
            aliases = sorted({str(item).strip() for item in [*aliases, *candidate.get("aliases", []),
                candidate.get("title", ""), candidate.get("source_title", "")] if str(item).strip()})[:30]
            source_row = connection.execute("SELECT trust_level FROM sources WHERE id=?", (source_id,)).fetchone()
            trusted = bool(source_row and source_row["trust_level"] in {"official", "association"})
            has_date_evidence = any(item.get("field") in {"start_date", "registration_start", "deadline", "result_date"}
                                    for item in candidate.get("field_evidence", []))
            verified_at = now if trusted and has_date_evidence else None
            registration_url = candidate.get("registration_url") or ""
            registration_status = candidate.get("registration_url_status") or ("candidate" if registration_url else "")
            connection.execute("""UPDATE opportunities SET
                start_date=COALESCE(?,start_date),event_end_date=COALESCE(?,event_end_date),
                event_start_at=COALESCE(?,event_start_at),event_end_at=COALESCE(?,event_end_at),
                event_timezone=COALESCE(NULLIF(?,''),event_timezone),
                date_precision=CASE WHEN ?<>'unknown' THEN ? ELSE date_precision END,
                edition=COALESCE(NULLIF(?,''),edition),track=COALESCE(NULLIF(?,''),track),
                sub_event=COALESCE(NULLIF(?,''),sub_event),aliases_json=?,
                registration_url=COALESCE(NULLIF(?,''),registration_url),
                registration_url_status=CASE WHEN ?<>'' THEN ? ELSE registration_url_status END,
                last_verified_at=COALESCE(?,last_verified_at)
                WHERE id=?""",
                (candidate.get("start_date"),candidate.get("event_end_date"),candidate.get("event_start_at"),
                 candidate.get("event_end_at"),candidate.get("event_timezone") or "",
                 candidate.get("date_precision") or "unknown",candidate.get("date_precision") or "unknown",
                 candidate.get("edition") or "",candidate.get("track") or "",candidate.get("sub_event") or "",
                 json.dumps(aliases,ensure_ascii=False),registration_url,registration_status,registration_status,
                 verified_at,opportunity_id))
        return opportunity_id
    def update_application_status(self, opportunity_id: str, status: str, note: str = "") -> dict | None:
        if status not in {"not_applied", "applied_pending", "accepted", "rejected"}:
            raise ValueError(f"Unsupported application status: {status}")
        with self.connect() as connection:
            connection.execute(
                "UPDATE opportunities SET application_status=?,review_note=CASE WHEN ?<>'' THEN ? ELSE review_note END,updated_at=? WHERE id=?",
                (status, note[:2000], note[:2000], utc_now(), opportunity_id),
            )
            row = connection.execute(
                "SELECT opportunities.*, sources.name AS source_name, sources.trust_level AS source_trust_level "
                "FROM opportunities LEFT JOIN sources ON sources.id=opportunities.source_id WHERE opportunities.id=?",
                (opportunity_id,),
            ).fetchone()
        return self.get_opportunity(opportunity_id) if row else None

    def update_opportunity_date(self, opportunity_id: str, kind: str, value: str | None) -> dict | None:
        if kind not in {"registration_start", "deadline", "result_date"}:
            raise ValueError(f"Unsupported opportunity date kind: {kind}")
        if value:
            date.fromisoformat(value)
        column = kind
        with self.connect() as connection:
            connection.execute(
                f"UPDATE opportunities SET {column}=?,{kind}_overridden=1,updated_at=? WHERE id=?",
                (value, utc_now(), opportunity_id),
            )
            if kind == "deadline":
                connection.execute(
                    "UPDATE opportunities SET deadline_status=CASE WHEN deadline IS NULL THEN 'unknown' WHEN deadline>=date('now') THEN 'open' ELSE 'closed' END WHERE id=?",
                    (opportunity_id,),
                )
            row = connection.execute(
                "SELECT opportunities.*, sources.name AS source_name, sources.trust_level AS source_trust_level "
                "FROM opportunities LEFT JOIN sources ON sources.id=opportunities.source_id WHERE opportunities.id=?",
                (opportunity_id,),
            ).fetchone()
        return self.get_opportunity(opportunity_id) if row else None

    def mark_opportunity_low_confidence(self, discovery_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE opportunities SET confidence='low',updated_at=? WHERE discovery_id=? AND review_status='pending'",
                (utc_now(), discovery_id),
            )

    def list_opportunities(self, category: str | None = None, deadline_status: str | None = None,
                           review_status: str | None = None, query: str | None = None,
                           limit: int = 100, offset: int = 0, opportunity_id: str | None = None,
                           include_history: bool = False) -> list[dict]:
        clauses, values = [], []
        if not opportunity_id and review_status != "rejected":
            clauses.append("opportunities.source_id!='github-robotics-topics' AND NOT is_repository_resource(opportunities.canonical_url)")
        if category:
            clauses.append("opportunities.category=?")
            values.append(category)
        if deadline_status:
            clauses.append("opportunities.deadline_status=?")
            values.append(deadline_status)
        if review_status:
            clauses.append("opportunities.review_status=?")
            values.append(review_status)
        if query:
            clauses.append("(opportunities.title LIKE ? OR opportunities.summary LIKE ? OR opportunities.tags_json LIKE ? OR opportunities.geography LIKE ? OR opportunities.organizer LIKE ? OR opportunities.participation_scope LIKE ?)")
            pattern = f"%{query}%"
            values.extend([pattern, pattern, pattern, pattern, pattern, pattern])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"SELECT opportunities.*,sources.name AS source_name,sources.trust_level AS source_trust_level,discoveries.metadata_json AS discovery_metadata_json FROM opportunities LEFT JOIN sources ON sources.id=opportunities.source_id LEFT JOIN discoveries ON discoveries.id=opportunities.discovery_id{where}",
                values,
            ).fetchall()
            groups = _group_opportunity_rows(rows)
            if opportunity_id:
                groups = [group for group in groups if any(item.get("id") == opportunity_id for item in group)]

            status_priority = {"accepted": 4, "applied_pending": 3, "rejected": 2, "not_applied": 1}
            review_priority = {"accepted": 2, "rejected": 1, "pending": 0}
            deduplicated: list[dict] = []
            for group in groups:
                group.sort(key=lambda item: (status_priority.get(item.get("application_status"), 0), review_priority.get(item.get("review_status"), 0), item.get("updated_at", "")), reverse=True)
                primary = dict(group[0])
                reported_countries: set[str] = set()
                for item in group:
                    try:
                        metadata = json.loads(item.get("discovery_metadata_json") or "{}")
                    except (TypeError, json.JSONDecodeError):
                        metadata = {}
                    reported = str(metadata.get("country_reported") or "").strip().casefold()
                    if reported:
                        reported_countries.add(reported)
                locations = _merge_values(*(item.get("event_location") or item.get("geography", "") for item in group))
                formats = _merge_delivery_formats(*(item.get("delivery_format", "unknown") for item in group))
                if formats == "online":
                    locations = ""
                    country_evidence = ""
                else:
                    country_evidence = locations
                primary["event_country"] = infer_event_country(country_evidence, reported_countries)
                primary["event_location"] = locations
                primary["delivery_format"] = formats
                primary["geography"] = locations or ("线上活动（无实体举办地）" if formats == "online" else "地点待核实")
                primary["participation_scope"] = _merge_values(*(item.get("participation_scope", "") for item in group))
                primary["organizer_location"] = _merge_values(*(item.get("organizer_location", "") for item in group))
                if not primary.get("registration_start_overridden"):
                    dates = [item.get("registration_start") for item in group if item.get("registration_start")]
                    primary["registration_start"] = min(dates) if dates else None
                if not primary.get("deadline_overridden"):
                    dates = [item.get("deadline") for item in group if item.get("deadline")]
                    primary["deadline"] = max(dates) if dates else None
                if not primary.get("result_date_overridden"):
                    dates = [item.get("result_date") for item in group if item.get("result_date")]
                    primary["result_date"] = max(dates) if dates else None
                submission_dates = [item.get("submission_deadline") for item in group if item.get("submission_deadline")]
                primary["submission_deadline"] = max(submission_dates) if submission_dates else None
                for field in ("start_date", "event_start_at"):
                    dates = [item.get(field) for item in group if item.get(field)]
                    if dates:
                        primary[field] = min(dates)
                for field in ("event_end_date", "event_end_at"):
                    dates = [item.get(field) for item in group if item.get(field)]
                    if dates:
                        primary[field] = max(dates)
                primary["deadline_status"] = "unknown" if not primary.get("deadline") else "open" if primary["deadline"] >= date.today().isoformat() else "closed"
                primary["summary"] = max((item.get("summary", "") for item in group), key=len)
                snippets = list(dict.fromkeys(item.get("evidence_snippet", "") for item in group if item.get("evidence_snippet")))
                primary["evidence_snippet"] = "；".join(snippets)[:1400]
                tag_values: set[str] = set()
                for item in group:
                    try:
                        tag_values.update(json.loads(item.get("tags_json", "[]") or "[]"))
                    except (TypeError, json.JSONDecodeError):
                        continue
                primary["tags_json"] = json.dumps(sorted(tag_values), ensure_ascii=False)
                ids = [item["id"] for item in group]
                primary["related_opportunity_ids"] = ids
                if not primary.get("registration_url"):
                    primary["registration_url"] = next((item.get("registration_url") for item in group if item.get("registration_url")), "")
                placeholders = ",".join("?" for _ in ids)
                source_rows = connection.execute(
                    f"""SELECT os.source_id,os.canonical_url,os.source_title,os.evidence_snippet,os.last_seen_at,
                        s.name AS source_name,s.trust_level AS source_trust_level
                        FROM opportunity_sources os LEFT JOIN sources s ON s.id=os.source_id
                        WHERE os.opportunity_id IN ({placeholders}) ORDER BY os.last_seen_at DESC""",
                    ids,
                ).fetchall()
                sources: list[dict] = []
                seen_sources: set[tuple[str, str]] = set()
                for source_row in source_rows:
                    source_value = dict(source_row)
                    key = (source_value.get("source_id", ""), source_value.get("canonical_url", ""))
                    if key in seen_sources:
                        continue
                    seen_sources.add(key)
                    sources.append({
                        "source_id": source_value.get("source_id", ""),
                        "name": source_value.get("source_name", ""),
                        "url": source_value.get("canonical_url", ""),
                        "title": source_value.get("source_title", ""),
                        "trust_level": source_value.get("source_trust_level", ""),
                        "last_seen_at": source_value.get("last_seen_at", ""),
                        "evidence_snippet": source_value.get("evidence_snippet", ""),
                    })
                if not sources:
                    sources = [{"source_id": primary.get("source_id", ""), "name": primary.get("source_name", ""),
                                "url": primary.get("evidence_url", ""), "title": primary.get("source_title", primary.get("title", "")),
                                "trust_level": primary.get("source_trust_level", ""), "last_seen_at": primary.get("updated_at", ""),
                                "evidence_snippet": primary.get("evidence_snippet", "")}]
                primary["sources"] = sources
                primary["source_count"] = len(sources) or 1
                field_rows = connection.execute(f"""SELECT e.field,e.value,e.quote,e.url,e.method,e.source_id,e.observed_at,s.trust_level
                    FROM opportunity_field_evidence e JOIN sources s ON s.id=e.source_id
                    WHERE e.opportunity_id IN ({placeholders}) ORDER BY e.observed_at DESC""", ids).fetchall()
                primary["field_evidence"] = [dict(row) for row in field_rows]
                primary["field_conflicts"] = {}
                for field in ("registration_start", "deadline", "submission_deadline", "result_date"):
                    values = sorted({row["value"] for row in field_rows if row["field"] == field})
                    if len(values) > 1:
                        primary["field_conflicts"][field] = values
                from .date_verification import attach_date_verification
                attach_date_verification(primary, field_rows)
                visibility_status, visibility_reason = classify_opportunity_visibility(primary)
                primary["visibility_status"] = visibility_status
                primary["visibility_reason"] = visibility_reason
                rejected = primary.get("review_status") == "rejected" or primary.get("application_status") == "rejected"
                followed = connection.execute(f"SELECT 1 FROM radar_follows WHERE opportunity_id IN ({placeholders}) LIMIT 1", ids).fetchone() is not None
                primary["is_followed"] = followed
                if include_history or review_status == "rejected" or (not rejected and visibility_status in {"active", "upcoming"}):
                    decorated = _decorate_opportunity(primary)
                    tracked = followed or decorated.get("application_status") in {"applied_pending", "accepted", "rejected"} or decorated.get("review_status") == "accepted"
                    if not include_history and review_status != "rejected" and not tracked:
                        if decorated.get("value_score", 0) < 18:
                            continue
                        if decorated.get("participation_fit") in {"overseas_offline", "overseas_restricted_online"}:
                            continue
                    deduplicated.append(decorated)

        deduplicated.sort(key=lambda item: (
            -(item.get("priority_score") or 0),
            0 if item.get("delivery_format") == "offline" else 1 if item.get("delivery_format") == "hybrid" else 2 if item.get("delivery_format") == "online" else 3,
            0 if _shenzhen_status(item.get("event_location", ""), item.get("delivery_format", "unknown")) == "yes" else 1,
            item.get("deadline") or "9999-99-99", item.get("updated_at", ""),
        ))
        start = max(0, offset)
        end = start + max(1, min(limit, 5000))
        return deduplicated[start:end]
    def get_opportunity(self, opportunity_id: str):
        rows = self.list_opportunities(opportunity_id=opportunity_id,limit=1,include_history=True)
        return rows[0] if rows else None

    def list_discoveries(self, source_id: str | None = None, limit: int = 100) -> list[dict]:
        with self.connect() as connection:
            if source_id:
                rows = connection.execute(
                    "SELECT * FROM discoveries WHERE source_id=? ORDER BY fetched_at DESC LIMIT ?",
                    (source_id, max(1, min(limit, 500))),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM discoveries ORDER BY fetched_at DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
                ).fetchall()
        result = []
        for row in rows:
            value = dict(row)
            value["metadata"] = json.loads(value.pop("metadata_json"))
            result.append(value)
        return result

    def list_catalog_leads(self, limit: int = 100) -> list[dict]:
        """Separate read-only lead list: never enters the opportunity/calendar tables."""
        from .identity import normalize_identity_text
        with self.connect() as connection:
            rows = connection.execute("""SELECT d.id,d.title,d.canonical_url,d.fetched_at,d.metadata_json,
                s.name AS source_name FROM discoveries d JOIN sources s ON s.id=d.source_id
                WHERE json_extract(d.metadata_json,'$.catalog_candidate')=1
                AND COALESCE(json_extract(d.metadata_json,'$.catalog_resolved'),0)=0
                ORDER BY d.fetched_at DESC LIMIT 1000""").fetchall()
            existing = connection.execute("SELECT title,canonical_url FROM opportunities WHERE review_status!='rejected'").fetchall()
        formal_names = {normalize_identity_text(row["title"]) for row in existing}
        formal_urls = {row["canonical_url"] for row in existing}
        output, seen = [], set()
        for row in rows:
            meta = json.loads(row["metadata_json"])
            publishers = [u for u in meta.get("publisher_links", []) if isinstance(u, str) and u.startswith(("https://", "http://"))]
            name = normalize_identity_text(row["title"])
            if not name or name in formal_names or any(u in formal_urls for u in publishers):
                continue
            # Exact shared publisher URL, otherwise keep undated same-title leads separate.
            key = publishers[0] if publishers else name if re.search(r"20\d{2}", row["title"]) else row["canonical_url"]
            if key in seen:
                continue
            seen.add(key)
            output.append({"id": row["id"], "title": row["title"], "url": row["canonical_url"],
                "source_name": row["source_name"], "publisher_url": publishers[0] if publishers else "",
                "fetched_at": row["fetched_at"], "reason": "官方页面待核实" if publishers else "官方链接待核实"})
            if len(output) >= max(1, min(limit, 500)):
                break
        return output

    def review_opportunity(self, opportunity_id: str, review_status: str, note: str = "") -> dict | None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE opportunities SET review_status=?,review_note=?,updated_at=? WHERE id=?",
                (review_status, note[:2000], utc_now(), opportunity_id),
            )
            row = connection.execute(
                "SELECT opportunities.*, sources.name AS source_name, sources.trust_level AS source_trust_level "
                "FROM opportunities LEFT JOIN sources ON sources.id=opportunities.source_id WHERE opportunities.id=?",
                (opportunity_id,),
            ).fetchone()
        if not row:
            return None
        return _decorate_opportunity(dict(row))

    def counts(self) -> dict:
        with self.connect() as connection:
            result = {
                "sources": connection.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                "enabled_sources": connection.execute("SELECT COUNT(*) FROM sources WHERE enabled=1").fetchone()[0],
                "discoveries": connection.execute("SELECT COUNT(*) FROM discoveries").fetchone()[0],
            }
        all_records = self.list_opportunities(limit=5000, include_history=True)
        visible_records = self.list_opportunities(limit=5000)
        result.update({
            "total_opportunities": len(all_records),

            "opportunities": len(visible_records),
            "pending_review": sum(item.get("review_status") == "pending" for item in visible_records),
            "historical_opportunities": sum(item.get("visibility_status") == "historical" for item in all_records),
            "needs_verification": sum(item.get("visibility_status") == "needs_verification" for item in all_records),
            "upcoming_opportunities": sum(item.get("visibility_status") == "upcoming" for item in visible_records),
        })
        return result