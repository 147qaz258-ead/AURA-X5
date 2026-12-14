"""AURA-X5 Dual-Mode Persistent Memory Store (Phase 1).

Stores every non-sensitive proactive memory in two synchronized formats:
  1. SQLite index: `aura_x5/logs/memories/aura_memory.db` (structured query by keyword/scene/date)
  2. Daily human-readable Markdown diary: `aura_x5/logs/memories/YYYY-MM-DD.md`
"""
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional


@dataclass
class MemoryRecord:
    id: int
    ts: float
    date_str: str
    time_str: str
    scene: str
    window_title: str
    agent: str
    title: str
    summary: str
    memory_note: str
    pet_mood: str = "idle"
    action_type: str = "notify_only"
    clipboard_text: str = ""
    frame_id: str = ""
    frame_sha256: str = ""
    tags: str = ""
    source: str = "pc_vlm"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_ui_entry(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "time": self.time_str,
            "date": self.date_str,
            "agent": self.agent,
            "scene": self.scene,
            "title": self.title,
            "text": self.memory_note or self.summary,
            "window_title": self.window_title,
            "source": self.source,
        }


class MemoryStore:
    """Thread-safe SQLite + Daily Markdown persistent memory store."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = Path(base_dir) if base_dir else (Path(__file__).resolve().parents[1] / "logs" / "memories")
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "aura_memory.db"
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    date_str TEXT NOT NULL,
                    time_str TEXT NOT NULL,
                    scene TEXT NOT NULL,
                    window_title TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    memory_note TEXT NOT NULL,
                    pet_mood TEXT NOT NULL DEFAULT 'idle',
                    action_type TEXT NOT NULL DEFAULT 'notify_only',
                    clipboard_text TEXT NOT NULL DEFAULT '',
                    frame_id TEXT NOT NULL DEFAULT '',
                    frame_sha256 TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'pc_vlm'
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_date ON memories(date_str)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_scene ON memories(scene)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_ts ON memories(ts DESC)")
            conn.commit()

    def _append_markdown(self, rec: MemoryRecord) -> Path:
        md_path = self.base_dir / f"{rec.date_str}.md"
        if not md_path.exists():
            md_path.write_text(f"# AURA-X5 每日记忆日记 ({rec.date_str})\n\n", encoding="utf-8")
        tags_part = f" · 标签：`{rec.tags}`" if rec.tags else ""
        lines = [
            f"## [{rec.time_str}] {rec.title}",
            f"- **场景**：`{rec.scene}` · **角色**：{rec.agent} · **来源**：`{rec.source}`{tags_part}",
            f"- **窗口**：{rec.window_title}",
            f"- **记忆要点**：{rec.memory_note}",
        ]
        if rec.summary and rec.summary != rec.memory_note:
            lines.append(f"- **画面摘要**：{rec.summary}")
        if rec.clipboard_text:
            lines.append(f"- **建议复制内容**：`{rec.clipboard_text[:120]}`")
        lines.append("")
        with md_path.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return md_path

    def add_memory(
        self,
        *,
        scene: str,
        window_title: str,
        agent: str,
        title: str,
        summary: str,
        memory_note: str,
        pet_mood: str = "idle",
        action_type: str = "notify_only",
        clipboard_text: str = "",
        frame_id: str = "",
        frame_sha256: str = "",
        tags: str = "",
        source: str = "pc_vlm",
        ts: Optional[float] = None,
    ) -> MemoryRecord:
        now = ts if ts is not None else time.time()
        dt = datetime.fromtimestamp(now)
        date_str = dt.strftime("%Y-%m-%d")
        time_str = dt.strftime("%H:%M")

        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO memories (
                    ts, date_str, time_str, scene, window_title, agent,
                    title, summary, memory_note, pet_mood, action_type,
                    clipboard_text, frame_id, frame_sha256, tags, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    date_str,
                    time_str,
                    scene or "general",
                    window_title or "Desktop",
                    agent or "记忆管家",
                    title or "桌面记录",
                    summary or "",
                    memory_note or summary or title,
                    pet_mood or "idle",
                    action_type or "notify_only",
                    clipboard_text or "",
                    frame_id or "",
                    frame_sha256 or "",
                    tags or "",
                    source or "pc_vlm",
                ),
            )
            row_id = int(cur.lastrowid)
            conn.commit()

        rec = MemoryRecord(
            id=row_id,
            ts=now,
            date_str=date_str,
            time_str=time_str,
            scene=scene or "general",
            window_title=window_title or "Desktop",
            agent=agent or "记忆管家",
            title=title or "桌面记录",
            summary=summary or "",
            memory_note=memory_note or summary or title,
            pet_mood=pet_mood or "idle",
            action_type=action_type or "notify_only",
            clipboard_text=clipboard_text or "",
            frame_id=frame_id or "",
            frame_sha256=frame_sha256 or "",
            tags=tags or "",
            source=source or "pc_vlm",
        )
        self._append_markdown(rec)
        return rec

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(**dict(row))

    def search(
        self,
        query: str = "",
        scene: str = "",
        date_str: str = "",
        limit: int = 20,
    ) -> List[MemoryRecord]:
        clauses = []
        params: List[Any] = []
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append(
                "(title LIKE ? OR summary LIKE ? OR memory_note LIKE ? OR window_title LIKE ? OR tags LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        if scene and scene.strip():
            clauses.append("scene = ?")
            params.append(scene.strip())
        if date_str and date_str.strip():
            clauses.append("date_str = ?")
            params.append(date_str.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM memories {where_sql} ORDER BY ts DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_record(r) for r in rows]

    def list_recent(self, limit: int = 12) -> List[MemoryRecord]:
        return self.search(limit=limit)

    def get_daily_markdown(self, date_str: Optional[str] = None) -> str:
        target_date = date_str or time.strftime("%Y-%m-%d")
        md_path = self.base_dir / f"{target_date}.md"
        if not md_path.exists():
            return ""
        return md_path.read_text(encoding="utf-8")

    def stats(self) -> Dict[str, Any]:
        today = time.strftime("%Y-%m-%d")
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            today_cnt = conn.execute("SELECT COUNT(*) FROM memories WHERE date_str = ?", (today,)).fetchone()[0]
            scene_rows = conn.execute(
                "SELECT scene, COUNT(*) AS cnt FROM memories GROUP BY scene ORDER BY cnt DESC LIMIT 8"
            ).fetchall()
        return {
            "total": int(total),
            "today": int(today_cnt),
            "scenes": {r["scene"]: int(r["cnt"]) for r in scene_rows},
            "db_path": str(self.db_path),
        }
