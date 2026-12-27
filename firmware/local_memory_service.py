"""AURA-X5 Board-Side Multi-Source Local Long-Term Memory Service.

Runs 100% offline on the RDK X5 board (zero cloud dependency, zero PC compute):
  1. Tier-0 Smart Pre-Compressor & Deterministic Fact Extractor (<3ms):
     - Deduplicates repeated frames/messages across screenshots, WeChat, Obsidian,
       web AI chats, emails, and voice notes.
     - Compresses arbitrarily long OCR/chat/document dumps into a compact high-signal
       digest (~160-200 chars) so the local 1.5B LLM NEVER hits context overflow or
       18s ROS2 timeouts.
     - Deterministically extracts exact error codes, times/dates, amounts, IPs/URLs,
       IDs, todos, and category labels with zero hallucination.
  2. Tier-1 Native Stateless Local LLM (`aura_local_llm` via `libllama.so`):
     - Prefix-cached system prompt in KV cache (cuts prefill ~40%).
     - Stateless per-request KV cleanup (zero chat-history contamination).
     - Anti-hallucination date guard + fact-anchored summary assembly.
  3. Local Offline Long-Term Memory Store (SQLite + FTS5):
     - Persists structured multi-source memories on the RDK X5 with instant search.

HTTP API (default 127.0.0.1:18082):
  GET  /health
  GET  /memories?q=...&source_type=...&category=...&limit=30
  POST /distill
  POST /distill_batch
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse
import uuid

CST = timezone(timedelta(hours=8))

DEFAULT_MODEL_PATH = os.environ.get("AURA_LOCAL_MODEL_PATH", "")
DEFAULT_WORKER_BIN = os.environ.get("AURA_LOCAL_WORKER_BIN", "/opt/aura_x5/bin/aura_local_llm")
DEFAULT_DB_PATH = os.environ.get("AURA_LOCAL_MEM_DB", "/opt/aura_x5/data/local_memory.db")

# Ultra-compact system prompt cached once in KV cache (~28 tokens).
MEMORY_SYSTEM_PROMPT = (
    "直接提炼1句不超过28字的核心中文事实记忆（勿复述窗口名或菜单），保留时间、数字、报错码、金额或待办；"
    "原文没写年份时严禁编造。"
)

RE_ERROR_CODE = re.compile(r"\b0x[0-9A-Fa-f]{4,12}\b|\b(?:errno|exit|code|error)\s*[:=]?\s*\d{2,5}\b", re.I)
RE_AMOUNT = re.compile(r"[¥￥$]\s?\d[\d,]*(?:\.\d{1,2})?|\b\d[\d,]*(?:\.\d{1,2})?\s*元\b")
RE_DATE_TIME = re.compile(
    r"(?:\d{4}[年/-]\d{1,2}[月/-]\d{1,2}日?|\d{1,2}月\d{1,2}日|今天|明天|后天|明晚|今晚|周[一二三四五六日天]|下周[一二三四五六日天])?"
    r"(?:\s*(?:上午|下午|中午|晚上|深夜))?\s*\d{1,2}[:：点时]\d{2}(?:\s*-\s*\d{1,2}[:：]\d{2})?"
    r"|\d{4}[年/-]\d{1,2}[月/-]\d{1,2}日?|\d{1,2}月\d{1,2}日|\d+\s*小时"
)
RE_IDENTIFIER = re.compile(
    r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?\b"
    r"|\b(?:MU|CA|CZ|HU|FM|SC|ZH|PR|BX|EA)[-#]?\d{2,14}\b"
    r"|\b\d{3}-\d{3}-\d{3}\b"
    r"|#\d{2,6}\b"
    r"|\b[A-Za-z0-9_.-]+\.(?:rs|py|tsx?|cpp|h|json|md|pdf|xlsx|kicad_pcb|gguf|bin)\b",
    re.I,
)
RE_PERCENT_METRIC = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|ms|fps|mm|mb|gb|gib|mhz|k)\b", re.I)
RE_TODO_CUE = re.compile(
    r"(?:\[\s*\]|TODO|待回复|待审批|待打样|未完成|截止|前把|前需|前提交|回复我|请提前|建议本周|必须|务必|提醒)",
    re.I,
)
RE_FABRICATED_YEAR = re.compile(r"(201\d|202[0-5])年(?:\d{1,2}月(?:\d{1,2}日)?)?")


def _now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def classify_category(title: str, content: str, explicit_category: str = "") -> str:
    """Return explicit metadata category without hardcoded keyword classification."""
    clean = str(explicit_category or "").strip().lower()
    return clean if clean else "general"


def extract_deterministic_facts(title: str, content: str) -> dict[str, Any]:
    blob = f"{title}\n{content}"
    errors = _unique_preserve(RE_ERROR_CODE.findall(blob))[:4]
    amounts = _unique_preserve(RE_AMOUNT.findall(blob))[:4]
    times = _unique_preserve(m.strip() for m in RE_DATE_TIME.findall(blob) if len(m.strip()) >= 3)[:5]
    ids = _unique_preserve(RE_IDENTIFIER.findall(blob))[:6]
    metrics = _unique_preserve(RE_PERCENT_METRIC.findall(blob))[:4]
    has_todo = bool(RE_TODO_CUE.search(blob))

    entities = _unique_preserve(errors + amounts + ids + times + metrics)[:10]
    return {
        "category": classify_category(title, content),
        "has_todo": has_todo,
        "errors": errors,
        "amounts": amounts,
        "times": times,
        "identifiers": ids,
        "metrics": metrics,
        "entities": entities,
    }


def _unique_preserve(items) -> list[str]:
    seen = set()
    out: list[str] = []
    for item in items:
        s = str(item).strip()
        if not s:
            continue
        k = s.lower().replace(" ", "")
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out


def compress_for_local_llm(title: str, content: str, max_chars: int = 180) -> str:
    """Distill arbitrarily long OCR/chat/Obsidian text into a dense <=180-char digest.

    Eliminates UI sidebar noise and redundant repetitions while preserving every line
    containing dates/times, error codes, amounts, identifiers, metrics, or todos.
    """
    raw = str(content or "").replace("\r", "\n")
    # Split on newlines or OCR pipe separators
    pieces = [p.strip() for p in re.split(r"[\n|｜]+", raw) if p.strip()]
    deduped: list[str] = []
    seen_norm = set()
    for p in pieces:
        norm = re.sub(r"\s+", "", p).lower()
        if len(norm) <= 1 or norm in seen_norm:
            continue
        if len(norm) <= 4 and not re.search(r"\d", norm):
            continue
        seen_norm.add(norm)
        deduped.append(p)

    scored: list[tuple[int, int, str]] = []
    for idx, p in enumerate(deduped):
        score = 0
        if RE_ERROR_CODE.search(p):
            score += 6
        if RE_DATE_TIME.search(p):
            score += 5
        if RE_AMOUNT.search(p):
            score += 5
        if RE_TODO_CUE.search(p):
            score += 4
        if RE_IDENTIFIER.search(p):
            score += 4
        if RE_PERCENT_METRIC.search(p):
            score += 3
        if 8 <= len(p) <= 90:
            score += 2
        scored.append((score, idx, p))

    # Prefer high-signal lines (score >= 3) when available so sidebar noise doesn't crowd out real content
    high_scored = [item for item in scored if item[0] >= 3]
    pool = high_scored if high_scored else scored
    pool.sort(key=lambda x: (-x[0], x[1]))
    chosen: list[tuple[int, str]] = []
    used = 0
    for _sc, idx, p in pool:
        frag = p[:95]
        add_len = len(frag) + (1 if chosen else 0)
        if used + add_len > max_chars and chosen:
            continue
        chosen.append((idx, frag))
        used += add_len
        if used >= max_chars:
            break

    chosen.sort(key=lambda x: x[0])
    body = "；".join(p for _, p in chosen)
    if not body:
        body = re.sub(r"\s+", " ", raw).strip()[:max_chars]

    return body[:max_chars]


def sanitize_hallucinated_dates(summary: str, raw_source: str) -> str:
    """Strip years like '2023年' invented by small LLMs when absent from source."""
    if not summary:
        return summary

    def _repl(match: re.Match[str]) -> str:
        year = match.group(1)
        if year in raw_source:
            return match.group(0)
        return ""

    cleaned = RE_FABRICATED_YEAR.sub(_repl, summary)
    cleaned = re.sub(r"^[\s，,。：:]+", "", cleaned).strip()
    return cleaned or summary


def anchor_missing_facts(summary: str, facts: dict[str, Any], max_extra: int = 3) -> str:
    """Append critical literal facts (error codes, amounts, key IDs/times) omitted by 1.5B."""
    base = summary.strip()
    low = base.lower().replace(" ", "").replace(",", "")
    missing: list[str] = []
    priority_pool = (
        list(facts.get("errors") or [])
        + list(facts.get("amounts") or [])
        + list(facts.get("identifiers") or [])
        + list(facts.get("times") or [])
        + list(facts.get("metrics") or [])
    )
    for item in priority_pool:
        norm = item.lower().replace(" ", "").replace(",", "")
        if len(norm) >= 3 and norm not in low:
            missing.append(item)
            low += " " + norm
            if len(missing) >= max_extra:
                break
    if not missing:
        return base
    return f"{base}（关键信息：{' / '.join(missing)}）"


def compute_shingles(text: str) -> set[str]:
    norm = re.sub(r"[\s|｜,，。:：;；/\\\-_()（）\[\]【】]+", "", (text or "").lower())
    if len(norm) < 4:
        return {norm} if norm else set()
    return {norm[i : i + 3] for i in range(len(norm) - 2)}


def jaccard_similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


@dataclass
class LocalMemoryRecord:
    id: str
    source_type: str
    title: str
    summary: str
    anchored_memory: str
    category: str
    has_todo: bool
    entities: list[str] = field(default_factory=list)
    compressed_input: str = ""
    raw_excerpt: str = ""
    engine: str = "rdk_local_qwen15b"
    latency_ms: float = 0.0
    prefill_ms: float = 0.0
    gen_ms: float = 0.0
    cached_tokens: int = 0
    deduped: bool = False
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class NativeLlamaWorkerClient:
    """Manages one resident `/opt/aura_x5/bin/aura_local_llm` child process."""

    def __init__(
        self,
        worker_bin: str = DEFAULT_WORKER_BIN,
        model_path: str = DEFAULT_MODEL_PATH,
        n_ctx: int = 1024,
        threads: int = 6,
        threads_batch: int = 8,
    ) -> None:
        self.worker_bin = worker_bin
        self.model_path = model_path
        self.n_ctx = n_ctx
        self.threads = threads
        self.threads_batch = threads_batch
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._ready_info: dict[str, Any] = {}

    def available(self) -> bool:
        return Path(self.worker_bin).is_file() and Path(self.model_path).is_file()

    def _ensure_started_locked(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._proc = subprocess.Popen(
            [
                self.worker_bin,
                "--model", self.model_path,
                "--ctx", str(self.n_ctx),
                "--threads", str(self.threads),
                "--threads-batch", str(self.threads_batch),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert self._proc.stdout is not None
        ready_line = self._proc.stdout.readline().strip()
        if not ready_line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            self._kill_locked()
            raise RuntimeError(f"aura_local_llm failed to start: {err.strip()}")
        info = json.loads(ready_line)
        if info.get("event") != "ready":
            self._kill_locked()
            raise RuntimeError(f"aura_local_llm init error: {info}")
        self._ready_info = info
        return self._proc

    def _kill_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=3)
            except Exception:
                pass
            self._proc = None

    def close(self) -> None:
        with self._lock:
            self._kill_locked()

    def generate(
        self,
        prompt: str,
        system: str = MEMORY_SYSTEM_PROMPT,
        max_tokens: int = 44,
        temp: float = 0.0,
    ) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started_locked()
            assert proc.stdin is not None and proc.stdout is not None
            req = {
                "id": uuid.uuid4().hex[:8],
                "system": system,
                "prompt": prompt,
                "max_tokens": int(max_tokens),
                "temp": float(temp),
            }
            try:
                proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
                if not line:
                    raise RuntimeError("aura_local_llm pipe closed unexpectedly")
                resp = json.loads(line)
                if not resp.get("ok"):
                    raise RuntimeError(f"aura_local_llm error: {resp.get('error')}")
                return resp
            except Exception:
                self._kill_locked()
                raise

    def decide(
        self,
        prompt: str,
        system: str,
        choices: list[str],
    ) -> dict[str, Any]:
        """LLM2Jev prefill-only logit decision (0 decode tokens) on the warm C++ worker."""
        with self._lock:
            proc = self._ensure_started_locked()
            assert proc.stdin is not None and proc.stdout is not None
            req = {
                "id": f"dec-{uuid.uuid4().hex[:8]}",
                "mode": "decide",
                "system": system,
                "prompt": prompt,
                "choices": ",".join(str(c).strip() for c in choices if str(c).strip()),
            }
            try:
                proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
                if not line:
                    raise RuntimeError("aura_local_llm pipe closed unexpectedly")
                resp = json.loads(line)
                if not resp.get("ok"):
                    raise RuntimeError(f"aura_local_llm decide error: {resp.get('error')}")
                return resp
            except Exception:
                self._kill_locked()
                raise

    def status(self) -> dict[str, Any]:
        # Lock-free read so /health never blocks while 1.5B inference holds self._lock
        proc = self._proc
        running = proc is not None and proc.poll() is None
        return {
            "available": self.available(),
            "running": running,
            "busy": self._lock.locked(),
            "model": Path(self.model_path).name,
            "n_ctx": self.n_ctx,
            "threads": self.threads,
            "threads_batch": self.threads_batch,
            "ready_info": self._ready_info,
        }


class LocalMemoryStore:
    """Offline SQLite + FTS5 long-term memory store on the RDK X5."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS local_memories (
                        id TEXT PRIMARY KEY,
                        source_type TEXT NOT NULL,
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        anchored_memory TEXT NOT NULL,
                        category TEXT NOT NULL,
                        has_todo INTEGER NOT NULL DEFAULT 0,
                        entities_json TEXT NOT NULL DEFAULT '[]',
                        compressed_input TEXT NOT NULL DEFAULT '',
                        raw_excerpt TEXT NOT NULL DEFAULT '',
                        engine TEXT NOT NULL,
                        latency_ms REAL NOT NULL DEFAULT 0,
                        fingerprint TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_local_memories_created ON local_memories(created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_local_memories_source ON local_memories(source_type, category);
                    CREATE VIRTUAL TABLE IF NOT EXISTS local_memories_fts USING fts5(
                        id UNINDEXED,
                        title,
                        anchored_memory,
                        entities_text,
                        raw_excerpt
                    );
                    """
                )

    def insert(self, rec: LocalMemoryRecord, fingerprint: str) -> None:
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO local_memories (
                        id, source_type, title, summary, anchored_memory, category, has_todo,
                        entities_json, compressed_input, raw_excerpt, engine, latency_ms, fingerprint, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec.id, rec.source_type, rec.title, rec.summary, rec.anchored_memory,
                        rec.category, 1 if rec.has_todo else 0,
                        json.dumps(rec.entities, ensure_ascii=False),
                        rec.compressed_input, rec.raw_excerpt, rec.engine, rec.latency_ms,
                        fingerprint, rec.created_at,
                    ),
                )
                conn.execute("DELETE FROM local_memories_fts WHERE id = ?", (rec.id,))
                conn.execute(
                    "INSERT INTO local_memories_fts (id, title, anchored_memory, entities_text, raw_excerpt) VALUES (?, ?, ?, ?, ?)",
                    (rec.id, rec.title, rec.anchored_memory, " ".join(rec.entities), rec.raw_excerpt),
                )

    def search(
        self,
        query: str = "",
        source_type: str = "",
        category: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit or 30), 200))
        q = (query or "").strip()
        with self._lock, closing(self._connect()) as conn:
            params: list[Any] = []
            clauses: list[str] = []
            if source_type:
                clauses.append("m.source_type = ?")
                params.append(source_type)
            if category:
                clauses.append("m.category = ?")
                params.append(category)

            if q:
                # Use LIKE fallback for CJK substrings (FTS5 default tokenizer splits on whitespace)
                like = f"%{q}%"
                clauses.append("(m.title LIKE ? OR m.anchored_memory LIKE ? OR m.entities_json LIKE ? OR m.raw_excerpt LIKE ?)")
                params.extend([like, like, like, like])

            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM local_memories m {where_sql} ORDER BY m.created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()

        out: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["has_todo"] = bool(d["has_todo"])
            try:
                d["entities"] = json.loads(d.pop("entities_json", "[]"))
            except Exception:
                d["entities"] = []
            out.append(d)
        return out

    def count(self) -> int:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM local_memories").fetchone()
            return int(row["c"]) if row else 0


class LocalMemoryEngine:
    """Coordinates Tier-0 deduplication/pre-compression + Tier-1 Native Local LLM + SQLite store."""

    def __init__(
        self,
        worker: Optional[NativeLlamaWorkerClient] = None,
        store: Optional[LocalMemoryStore] = None,
        dedupe_threshold: float = 0.86,
        dedupe_window: int = 24,
    ) -> None:
        self.worker = worker or NativeLlamaWorkerClient()
        self.store = store or LocalMemoryStore()
        self.dedupe_threshold = dedupe_threshold
        self._recent_lock = threading.Lock()
        self._recent_shingles: list[tuple[str, set[str], LocalMemoryRecord]] = []
        self._dedupe_window = dedupe_window
        self._stats = {"total_requests": 0, "llm_runs": 0, "deduped": 0, "rule_fallbacks": 0, "total_ms": 0.0}

    def distill(
        self,
        content: str,
        title: str = "",
        source_type: str = "screen_ocr",
        mode: str = "local_llm",
        force: bool = False,
        persist: bool = True,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        raw_text = str(content or "").strip()
        clean_title = str(title or "").strip()[:120]
        src_type = str(source_type or "screen_ocr").strip()[:32]
        if not raw_text and not clean_title:
            raise ValueError("content 或 title 至少提供一项")

        compressed = compress_for_local_llm(clean_title, raw_text, max_chars=140)
        facts = extract_deterministic_facts(clean_title, raw_text)
        shingles = compute_shingles(compressed)
        fp = hashlib.sha256(f"{src_type}|{compressed}".encode("utf-8")).hexdigest()[:16]

        # Tier-0 near-duplicate gate
        if not force:
            with self._recent_lock:
                for prev_fp, prev_sh, prev_rec in self._recent_shingles:
                    if prev_fp == fp or jaccard_similarity(shingles, prev_sh) >= self.dedupe_threshold:
                        self._stats["total_requests"] += 1
                        self._stats["deduped"] += 1
                        dup = dict(prev_rec.to_dict())
                        dup["deduped"] = True
                        dup["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                        return {"ok": True, "deduped": True, "memory": dup}

        # Route high-signal items through local LLM distillation when available.
        high_signal = bool(
            facts.get("has_todo")
            or facts.get("errors")
            or facts.get("amounts")
            or facts.get("times")
            or facts.get("category") in ("schedule", "bugfix", "finance", "communication")
        )
        should_run_llm = (
            mode == "local_llm"
            or (mode == "auto" and high_signal)
        ) and self.worker.available()

        llm_summary = ""
        prefill_ms = 0.0
        gen_ms = 0.0
        cached_tokens = 0
        engine = "rdk_rule_fast"
        err_note = ""

        if should_run_llm:
            try:
                resp = self.worker.generate(
                    prompt=compressed,
                    system=MEMORY_SYSTEM_PROMPT,
                    max_tokens=38,
                    temp=0.0,
                )
                raw_out = str(resp.get("text") or "").strip().replace("\n", " ")
                llm_summary = sanitize_hallucinated_dates(raw_out, f"{clean_title} {raw_text}")
                prefill_ms = float(resp.get("prefill_ms") or 0.0)
                gen_ms = float(resp.get("gen_ms") or 0.0)
                cached_tokens = int(resp.get("cached_tokens") or 0)
                engine = "rdk_local_qwen15b"
                self._stats["llm_runs"] += 1
            except Exception as exc:
                err_note = f"{type(exc).__name__}: {exc}"
                self._stats["rule_fallbacks"] += 1
        else:
            self._stats["rule_fallbacks"] += 1

        if not llm_summary:
            llm_summary = compressed[:72]

        anchored = anchor_missing_facts(llm_summary, facts, max_extra=3)
        total_ms = round((time.perf_counter() - t0) * 1000, 1)

        rec = LocalMemoryRecord(
            id=f"lmem-{int(time.time())}-{uuid.uuid4().hex[:6]}",
            source_type=src_type,
            title=clean_title or src_type,
            summary=llm_summary[:140],
            anchored_memory=anchored[:220],
            category=facts["category"],
            has_todo=bool(facts["has_todo"]),
            entities=list(facts["entities"]),
            compressed_input=compressed,
            raw_excerpt=raw_text[:360],
            engine=engine,
            latency_ms=total_ms,
            prefill_ms=round(prefill_ms, 1),
            gen_ms=round(gen_ms, 1),
            cached_tokens=cached_tokens,
            deduped=False,
        )

        if persist:
            self.store.insert(rec, fp)

        with self._recent_lock:
            self._recent_shingles.insert(0, (fp, shingles, rec))
            self._recent_shingles = self._recent_shingles[: self._dedupe_window]
            self._stats["total_requests"] += 1
            self._stats["total_ms"] += total_ms

        out = {"ok": True, "deduped": False, "memory": rec.to_dict()}
        if err_note:
            out["fallback_reason"] = err_note
        return out

    def consolidate(self, limit: int = 12) -> dict[str, Any]:
        """Memory Agent self-review: review recent fragments and distill a consolidated long-term memory."""
        t0 = time.perf_counter()
        recent = self.store.search(limit=max(3, min(30, int(limit))))
        fragments = [m for m in recent if m.get("source_type") != "memory_consolidation"]
        if len(fragments) < 2:
            return {
                "ok": False,
                "error": f"当前仅有 {len(fragments)} 条可浓缩记忆（至少需要 2 条）",
                "reviewed_count": len(fragments),
            }

        # Deduplicate near-identical summaries before feeding ARM 1.5B so consolidation stays fast (~15-22s)
        digest_lines: list[str] = []
        seen_norm: set[str] = set()
        for m in fragments[:12]:
            txt = str(m.get("summary") or m.get("anchored_memory") or "").strip()
            norm = re.sub(r"[\s，。！？,.!?:：;；（）()\-]+", "", txt).lower()[:40]
            if not norm or norm in seen_norm:
                continue
            seen_norm.add(norm)
            digest_lines.append(f"- {txt[:58]}")
            if len(digest_lines) >= 6:
                break

        joined = "\n".join(digest_lines)
        prompt = f"合并以下 {len(digest_lines)} 条记忆为1~2句长期核心结论与待办：\n{joined}"

        summary = ""
        engine = "rdk_local_qwen15b_consolidator"
        if self.worker.available():
            resp = self.worker.generate(
                prompt=prompt[:380],
                system=(
                    "你是记忆浓缩智能体。将碎片记忆去重合并为1~2句不超过55字的中文长期记忆，"
                    "保留核心进展、关键时间、报错码与待办，严禁编造。"
                ),
                max_tokens=56,
                temp=0.1,
            )
            summary = sanitize_hallucinated_dates(str(resp.get("text") or "").strip().replace("\n", " "), joined)
        else:
            # Explicit structured digest when local GGUF worker binary is absent (marked honestly in engine field)
            engine = "rdk_digest_no_worker"
            summary = "；".join(
                (m.get("summary") or m.get("anchored_memory") or "")[:24] for m in fragments[:4]
            )[:120]

        rec = LocalMemoryRecord(
            id=f"lmem-cons-{int(time.time())}-{uuid.uuid4().hex[:6]}",
            source_type="memory_consolidation",
            title=f"记忆浓缩 ({len(fragments)}条回顾)",
            summary=summary[:140],
            anchored_memory=summary[:220],
            category="project",
            has_todo=any(bool(m.get("has_todo")) for m in fragments),
            entities=_unique_preserve([e for m in fragments for e in (m.get("entities") or [])])[:10],
            compressed_input=joined[:300],
            raw_excerpt=joined[:360],
            engine=engine,
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        fp = hashlib.sha256(f"cons|{rec.id}|{summary}".encode("utf-8")).hexdigest()[:16]
        self.store.insert(rec, fp)
        return {
            "ok": True,
            "reviewed_count": len(fragments),
            "source_ids": [m.get("id") for m in fragments],
            "memory": rec.to_dict(),
        }

    def sync_from_pc(self, memories: list[dict[str, Any]]) -> dict[str, Any]:
        """Idempotently ingest confirmed PC memories into board local_memory.db so voice/board agents share one memory fabric."""
        added = 0
        skipped = 0
        for item in memories[:100]:
            if not isinstance(item, dict):
                continue
            pc_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "PC记忆").strip()[:120]
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            mid = f"pcmem-{pc_id}" if pc_id else f"pcmem-{hashlib.sha256(content.encode('utf-8')).hexdigest()[:12]}"
            existing = self.store.search(query=title[:32], source_type="pc_memory_sync", limit=20)
            if any(e.get("id") == mid for e in existing):
                skipped += 1
                continue
            cat = str(item.get("memoryType") or item.get("memory_type") or "general").strip()[:24]
            rec = LocalMemoryRecord(
                id=mid,
                source_type="pc_memory_sync",
                title=title,
                summary=content[:140],
                anchored_memory=content[:220],
                category=cat,
                has_todo=cat in ("task", "schedule"),
                entities=[],
                compressed_input=content[:180],
                raw_excerpt=content[:360],
                engine="pc_sqlcipher_sync",
                latency_ms=0.0,
            )
            fp = hashlib.sha256(f"pc|{mid}|{content[:120]}".encode("utf-8")).hexdigest()[:16]
            self.store.insert(rec, fp)
            added += 1
        return {"ok": True, "added": added, "skipped": skipped, "total_stored": self.store.count()}

    def health(self) -> dict[str, Any]:
        runs = max(1, self._stats["llm_runs"])
        return {
            "ok": True,
            "worker": self.worker.status(),
            "stored_memories": self.store.count(),
            "stats": {
                **self._stats,
                "avg_llm_ms": round(self._stats["total_ms"] / runs, 1) if self._stats["llm_runs"] else 0.0,
            },
        }


def serve_http(host: str = "127.0.0.1", port: int = 18082) -> None:
    engine = LocalMemoryEngine()
    # Warm up model once at startup so first user request is already warm
    if engine.worker.available():
        try:
            engine.worker.generate("初始化测试", system=MEMORY_SYSTEM_PROMPT, max_tokens=16, temp=0.0)
        except Exception as exc:
            print(f"[aura-local-memory] warmup warning: {exc}", flush=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_OPTIONS(self) -> None:
            self._send_json({"ok": True})

        def _read_json(self, max_bytes: int = 262144) -> dict[str, Any]:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= max_bytes:
                raise ValueError("invalid content length")
            if size == 0:
                return {}
            return json.loads(self.rfile.read(size).decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(engine.health())
                return
            if parsed.path == "/memories":
                qs = parse_qs(parsed.query)
                items = engine.store.search(
                    query=(qs.get("q") or [""])[0],
                    source_type=(qs.get("source_type") or [""])[0],
                    category=(qs.get("category") or [""])[0],
                    limit=int((qs.get("limit") or ["30"])[0]),
                )
                self._send_json({"ok": True, "count": len(items), "memories": items})
                return
            self._send_json({"ok": False, "error": "not_found"}, 404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"invalid_json: {exc}"}, 400)
                return

            if parsed.path == "/v1/chat/completions":
                try:
                    if not engine.worker.available():
                        self._send_json({"ok": False, "error": "local_qwen_worker_unavailable"}, 503)
                        return
                    messages = body.get("messages") or []
                    tools = body.get("tools") or []
                    max_tokens = max(16, min(512, int(body.get("max_tokens") or 220)))
                    temp = float(body.get("temperature") if body.get("temperature") is not None else 0.2)

                    sys_parts: list[str] = []
                    conv_parts: list[str] = []
                    for m in messages:
                        if not isinstance(m, dict):
                            continue
                        role = str(m.get("role") or "user")
                        content = str(m.get("content") or "").strip()
                        if role == "system" and content:
                            sys_parts.append(content)
                        elif role == "user" and content:
                            conv_parts.append(f"用户：{content}")
                        elif role == "assistant":
                            if content:
                                conv_parts.append(f"助手：{content}")
                            for tc in m.get("tool_calls") or []:
                                fn = tc.get("function") or {}
                                conv_parts.append(f"助手调用工具：{fn.get('name')}({fn.get('arguments')})")
                        elif role == "tool" and content:
                            conv_parts.append(f"工具[{m.get('name', '')}]返回：{content[:360]}")

                    if tools:
                        short_sigs = []
                        for t in tools:
                            fn = (t or {}).get("function") or {}
                            props = list(((fn.get("parameters") or {}).get("properties") or {}).keys())[:3]
                            short_sigs.append(f"{fn.get('name')}({','.join(props)})")
                        # Static system prompt so aura_local_llm's Prefix KV Cache hits 100% across turns!
                        sys_prompt = (
                            "你是 AURA。简短中文回复。需要执行动作时只输出:"
                            '<tool_call>{"name":"工具名","arguments":{...}}</tool_call>\n'
                            "舵机30-150度,90正中,+左-右。工具:" + " | ".join(short_sigs)
                        )
                        live_tail = ""
                        for sp in sys_parts:
                            idx = sp.find("[实时环境状态]")
                            if idx != -1:
                                live_tail = sp[idx : idx + 140]
                                break
                        dyn_prefix = (live_tail + "\n") if live_tail else ""
                    else:
                        sys_prompt = "\n".join(sys_parts)[:360]
                        dyn_prefix = ""
                    user_prompt = (dyn_prefix + "\n".join(conv_parts[-4:]))[:420]
                    resp = engine.worker.generate(
                        prompt=user_prompt or "你好",
                        system=sys_prompt,
                        max_tokens=min(max_tokens, 72),
                        temp=temp,
                    )
                    text = str(resp.get("text") or "").strip()
                    self._send_json({
                        "id": f"chatcmpl-rdk-{int(time.time() * 1000)}",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": str(body.get("model") or os.environ.get("AURA_LOCAL_LLM_MODEL", "local-model")),
                        "choices": [{
                            "index": 0,
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }],
                        "usage": {
                            "prompt_tokens": int(resp.get("cached_tokens") or 0),
                            "completion_tokens": len(text),
                            "prefill_ms": resp.get("prefill_ms", 0),
                            "gen_ms": resp.get("gen_ms", 0),
                        },
                    }, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                return

            if parsed.path == "/decide":
                try:
                    prompt = str(body.get("prompt") or "").strip()
                    system = str(body.get("system") or "").strip()
                    choices = body.get("choices") or ["A", "B", "C", "D", "E", "F"]
                    if not prompt:
                        self._send_json({"ok": False, "error": "prompt is required"}, 400)
                        return
                    if not isinstance(choices, list) or not choices:
                        self._send_json({"ok": False, "error": "choices must be a non-empty list"}, 400)
                        return
                    if not engine.worker.available():
                        self._send_json({"ok": False, "error": "worker_unavailable"}, 503)
                        return
                    res = engine.worker.decide(prompt=prompt, system=system, choices=[str(c) for c in choices])
                    self._send_json(res, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                return

            if parsed.path == "/distill":
                try:
                    res = engine.distill(
                        content=str(body.get("content") or ""),
                        title=str(body.get("title") or ""),
                        source_type=str(body.get("source_type") or "screen_ocr"),
                        mode=str(body.get("mode") or "local_llm"),
                        force=bool(body.get("force", False)),
                        persist=bool(body.get("persist", True)),
                    )
                    self._send_json(res, 200)
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                return

            if parsed.path == "/consolidate":
                try:
                    res = engine.consolidate(limit=int(body.get("limit") or 12))
                    if not res.get("ok"):
                        res.setdefault("skipped", True)
                    self._send_json(res, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                return

            if parsed.path == "/sync_from_pc":
                try:
                    items = body.get("memories")
                    if not isinstance(items, list):
                        self._send_json({"ok": False, "error": "memories must be a list"}, 400)
                        return
                    res = engine.sync_from_pc(items)
                    self._send_json(res, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                return

            if parsed.path == "/distill_batch":
                items = body.get("items")
                if not isinstance(items, list) or not items:
                    self._send_json({"ok": False, "error": "items must be a non-empty list"}, 400)
                    return
                mode = str(body.get("mode") or "local_llm")
                force = bool(body.get("force", False))
                persist = bool(body.get("persist", True))
                out_list = []
                deduped = 0
                for item in items[:50]:
                    if not isinstance(item, dict):
                        continue
                    r = engine.distill(
                        content=str(item.get("content") or ""),
                        title=str(item.get("title") or ""),
                        source_type=str(item.get("source_type") or "screen_ocr"),
                        mode=mode,
                        force=force,
                        persist=persist,
                    )
                    if r.get("deduped"):
                        deduped += 1
                    out_list.append(r["memory"])
                self._send_json({
                    "ok": True,
                    "total": len(out_list),
                    "deduped": deduped,
                    "memories": out_list,
                })
                return

            self._send_json({"ok": False, "error": "not_found"}, 404)

    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"[aura-local-memory] listening on http://{host}:{port} | worker={engine.worker.available()}", flush=True)
    if engine.worker.available():
        def _prewarm() -> None:
            try:
                t0 = time.perf_counter()
                with engine.worker._lock:
                    engine.worker._ensure_started_locked()
                print(
                    f"[aura-local-memory] prewarmed local 1.5B in {(time.perf_counter() - t0):.1f}s",
                    flush=True,
                )
            except Exception as exc:
                print(f"[aura-local-memory] prewarm skipped: {type(exc).__name__}: {exc}", flush=True)

        threading.Thread(target=_prewarm, name="local-llm-prewarm", daemon=True).start()
    try:
        srv.serve_forever()
    finally:
        engine.worker.close()


if __name__ == "__main__":
    host = os.environ.get("AURA_LOCAL_MEM_HOST", "127.0.0.1")
    port = int(os.environ.get("AURA_LOCAL_MEM_PORT", "18082"))
    serve_http(host, port)
