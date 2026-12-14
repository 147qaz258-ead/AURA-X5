"""LEGACY ARCHIVE STORE — NOT the official calendar source of truth.

Official schedules live exclusively in `apps/desktop-console` SQLCipher (`timeline.db`)
and are synced to RDK X5 via encrypted snapshots (`calendar_sync.rs` -> `calendar_sync.py`).
Keep this module strictly as a legacy read/import source for older host logs.
"""
DEPRECATED_LEGACY_CALENDAR_STORE = True
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional


DATE_MD_RE = re.compile(r"(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?")
TIME_HM_RE = re.compile(r"(上午|下午|晚上|今晚|明早|明晚)?\s*(\d{1,2})[:：点时](\d{1,2}|半)?")


@dataclass
class CalendarEvent:
    id: int
    date: str                 # YYYY-MM-DD
    start_time: str           # HH:MM
    end_time: str             # HH:MM or ""
    title: str
    summary: str
    project: str = "AURA-X5"
    confidence: str = "medium"       # low | medium | high
    review_state: str = "confirmed"  # pending_review | confirmed | rejected
    source: str = "aura_vlm"
    evidence_frame_id: str = ""
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def extract_schedule_from_text(text: str, now_dt: Optional[datetime] = None) -> Optional[Dict[str, str]]:
    """Extract a structured schedule candidate from Chinese/English OCR, VLM, or voice text."""
    raw = (text or "").strip()
    if not raw:
        return None
    ref = now_dt or datetime.now()
    target_date: Optional[datetime] = None

    if "后天" in raw:
        target_date = ref + timedelta(days=2)
    elif "明天" in raw or "明早" in raw or "明晚" in raw:
        target_date = ref + timedelta(days=1)
    elif "今天" in raw or "今晚" in raw:
        target_date = ref
    else:
        m_date = DATE_MD_RE.search(raw)
        if m_date:
            yr = int(m_date.group(1)) if m_date.group(1) else ref.year
            mo = int(m_date.group(2))
            dy = int(m_date.group(3))
            if 1 <= mo <= 12 and 1 <= dy <= 31:
                try:
                    target_date = datetime(yr, mo, dy)
                except ValueError:
                    target_date = None

    m_time = TIME_HM_RE.search(raw)
    if target_date is None and m_time is None:
        return None

    date_str = (target_date or ref).strftime("%Y-%m-%d")
    start_time = "09:00"
    if m_time:
        period = m_time.group(1) or ""
        hh = int(m_time.group(2))
        mm_raw = m_time.group(3)
        mm = 30 if mm_raw == "半" else (int(mm_raw) if mm_raw and mm_raw.isdigit() else 0)
        if period in ("下午", "晚上", "今晚", "明晚") and 1 <= hh <= 11:
            hh += 12
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            start_time = f"{hh:02d}:{mm:02d}"

    title = re.sub(r"\s+", " ", raw)[:36]
    return {
        "date": date_str,
        "start_time": start_time,
        "title": title,
        "summary": raw[:120],
    }


class CalendarBridge:
    """Deprecated SQLite legacy calendar archive. Default read-only to protect official desktop SQLCipher."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        seed_from_desktop_console: bool = False,
        *,
        read_only: bool = True,
    ):
        root = Path(__file__).resolve().parents[1]
        self.db_path = Path(db_path) if db_path else (root / "logs" / "calendar" / "aura_calendar.db")
        self.read_only = bool(read_only)
        self._lock = threading.Lock()
        if not self.read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()
            if seed_from_desktop_console:
                self._import_desktop_console_seeds(root.parent / "apps" / "desktop-console")

    def _ensure_writable(self) -> None:
        if self.read_only:
            raise PermissionError(
                "CalendarBridge is deprecated and read-only; write official schedules via desktop SQLCipher."
            )

    @contextmanager
    def _connect(self):
        if self.read_only:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        else:
            conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            if not self.read_only:
                conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS calendar_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    project TEXT NOT NULL DEFAULT 'AURA-X5',
                    confidence TEXT NOT NULL DEFAULT 'medium',
                    review_state TEXT NOT NULL DEFAULT 'confirmed',
                    source TEXT NOT NULL DEFAULT 'aura_vlm',
                    evidence_frame_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cal_date ON calendar_events(date, start_time)")

    def _import_desktop_console_seeds(self, console_dir: Path) -> None:
        seed_file = console_dir / "src-tauri" / "resources" / "competition_seed.json"
        if not seed_file.exists():
            return
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]
            if existing > 0:
                return
            try:
                items = json.loads(seed_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            now = time.time()
            for it in items:
                conn.execute(
                    """
                    INSERT INTO calendar_events (
                        date, start_time, end_time, title, summary, project,
                        confidence, review_state, source, evidence_frame_id, created_at
                    ) VALUES (?, ?, '', ?, ?, '赛事日历', ?, 'confirmed', 'desktop_console_seed', '', ?)
                    """,
                    (
                        str(it.get("date", "")),
                        str(it.get("start_time", "09:00")),
                        str(it.get("title", ""))[:64],
                        str(it.get("summary", ""))[:140],
                        str(it.get("confidence", "high")),
                        now,
                    ),
                )

    def add_event(
        self,
        *,
        date: str,
        start_time: str,
        title: str,
        summary: str = "",
        end_time: str = "",
        project: str = "AURA-X5",
        confidence: str = "medium",
        review_state: str = "confirmed",
        source: str = "aura_vlm",
        evidence_frame_id: str = "",
    ) -> CalendarEvent:
        self._ensure_writable()
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO calendar_events (
                    date, start_time, end_time, title, summary, project,
                    confidence, review_state, source, evidence_frame_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    date,
                    start_time,
                    end_time,
                    title[:64],
                    summary[:200],
                    project[:32],
                    confidence,
                    review_state,
                    source,
                    evidence_frame_id,
                    now,
                ),
            )
            row_id = int(cur.lastrowid)
        return CalendarEvent(
            id=row_id,
            date=date,
            start_time=start_time,
            end_time=end_time,
            title=title[:64],
            summary=summary[:200],
            project=project[:32],
            confidence=confidence,
            review_state=review_state,
            source=source,
            evidence_frame_id=evidence_frame_id,
            created_at=now,
        )

    def set_review_state(self, event_id: int, review_state: str) -> bool:
        self._ensure_writable()
        if review_state not in ("pending_review", "confirmed", "rejected"):
            raise ValueError(f"Invalid review_state: {review_state}")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE calendar_events SET review_state = ? WHERE id = ?",
                (review_state, int(event_id)),
            )
            return cur.rowcount > 0

    def list_month(self, month: str) -> List[CalendarEvent]:
        """Read a calendar month, including past events, without the upcoming-list fallback."""
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) or not self.db_path.is_file():
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE review_state != 'rejected' AND date BETWEEN ? AND ?
                ORDER BY date ASC, start_time ASC, id ASC
                """,
                (f"{month}-01", f"{month}-31"),
            ).fetchall()
        return [CalendarEvent(**dict(row)) for row in rows]

    def month_message(self, month: str) -> Dict[str, Any]:
        return {"type": "calendar_month_data", "month": month, "events": [e.to_dict() for e in self.list_month(month)]}

    def list_upcoming(self, from_date: Optional[str] = None, limit: int = 12) -> List[CalendarEvent]:
        if not self.db_path.is_file():
            return []
        start = from_date or time.strftime("%Y-%m-%d")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE review_state != 'rejected' AND date >= ?
                ORDER BY date ASC, start_time ASC
                LIMIT ?
                """,
                (start, max(1, min(int(limit), 100))),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    """
                    SELECT * FROM calendar_events
                    WHERE review_state != 'rejected'
                    ORDER BY date DESC, start_time DESC
                    LIMIT ?
                    """,
                    (max(1, min(int(limit), 100)),),
                ).fetchall()
        return [CalendarEvent(**dict(r)) for r in rows]

    def export_import_candidates(
        self, existing_official_events: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """Read-only scan of legacy archive records with deduplication against official calendar entries."""
        if not self.db_path.is_file():
            return {"legacy_db": str(self.db_path), "total": 0, "new_candidates": [], "duplicates": []}
        official_keys = {
            (
                str(ev.get("date", "")).strip(),
                str(ev.get("start_time", "")).strip(),
                str(ev.get("title", "")).strip().lower(),
            )
            for ev in (existing_official_events or [])
            if isinstance(ev, dict)
        }
        seen = set(official_keys)
        new_candidates: List[Dict[str, Any]] = []
        duplicates: List[Dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE review_state != 'rejected'
                ORDER BY date ASC, start_time ASC, id ASC
                """
            ).fetchall()
        for row in rows:
            item = dict(row)
            key = (
                str(item["date"]).strip(),
                str(item["start_time"]).strip(),
                str(item["title"]).strip().lower(),
            )
            candidate = {
                "legacy_id": item["id"],
                "date": item["date"],
                "start_time": item["start_time"],
                "end_time": item["end_time"] or None,
                "title": item["title"],
                "summary": item["summary"],
                "source": item["source"],
                "evidence_frame_id": item["evidence_frame_id"],
                "review_state": item["review_state"],
            }
            if key in seen:
                duplicates.append({**candidate, "duplicate_reason": "already_exists_or_repeated"})
            else:
                seen.add(key)
                new_candidates.append(candidate)
        return {
            "legacy_db": str(self.db_path),
            "total": len(rows),
            "new_candidates": new_candidates,
            "duplicates": duplicates,
        }
