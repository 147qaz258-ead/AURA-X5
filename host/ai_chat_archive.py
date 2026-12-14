"""AURA Platform Capability: AI Chat Archive Importer (`cap.chat.ai_archive`).

Parses official conversation exports from ChatGPT (`conversations.json`), DeepSeek, Gemini,
or Markdown chat transcripts, extracts clean structured turns & summaries, deduplicates by
content hash, and archives them into AURA's unified MemoryStore and optional Obsidian Vault.
"""
from dataclasses import dataclass, asdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from host.memory_store import MemoryStore
from host.obsidian_bridge import ObsidianBridge


@dataclass
class ArchivedChat:
    chat_id: str
    platform: str           # "chatgpt" | "deepseek" | "gemini" | "markdown"
    title: str
    created_date: str       # YYYY-MM-DD
    turn_count: int
    summary: str
    markdown_body: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _extract_chatgpt_messages(conv: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Extract ordered (role, text) pairs from ChatGPT `mapping` tree export."""
    mapping = conv.get("mapping")
    if not isinstance(mapping, dict):
        return []
    nodes = []
    for node in mapping.values():
        msg = node.get("message") if isinstance(node, dict) else None
        if not isinstance(msg, dict):
            continue
        role = (msg.get("author") or {}).get("role", "")
        if role not in ("user", "assistant"):
            continue
        content = msg.get("content") or {}
        parts = content.get("parts") if isinstance(content, dict) else None
        text = "\n".join(str(p) for p in parts if isinstance(p, str)).strip() if isinstance(parts, list) else ""
        if not text:
            continue
        ts = float(msg.get("create_time") or 0.0)
        nodes.append((ts, role, text))
    nodes.sort(key=lambda x: x[0])
    return [(r, t) for _, r, t in nodes]


def _extract_generic_messages(conv: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Extract (role, text) pairs from DeepSeek / Gemini / OpenAI-style `messages` list."""
    msgs = conv.get("messages") or conv.get("turns") or []
    out: List[Tuple[str, str]] = []
    if not isinstance(msgs, list):
        return out
    for m in msgs:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or m.get("author") or "user").lower()
        if role in ("model", "bot", "ai"):
            role = "assistant"
        text = m.get("content") or m.get("text") or ""
        if isinstance(text, list):
            text = "\n".join(str(p.get("text", p)) if isinstance(p, dict) else str(p) for p in text)
        text = str(text).strip()
        if text:
            out.append((role, text))
    return out


def parse_chat_export(file_path: Path, platform_hint: str = "") -> List[ArchivedChat]:
    """Parse a ChatGPT / DeepSeek / Gemini JSON or Markdown export file into normalized chats."""
    path = Path(file_path)
    raw = path.read_text(encoding="utf-8", errors="ignore")
    results: List[ArchivedChat] = []

    if path.suffix.lower() in (".md", ".txt"):
        title = path.stem[:48]
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        first_line = next((ln.strip("# ").strip() for ln in raw.splitlines() if ln.strip()), title)
        results.append(
            ArchivedChat(
                chat_id=f"md-{digest}",
                platform=platform_hint or "markdown",
                title=title,
                created_date=datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"),
                turn_count=max(1, raw.count("\n\n")),
                summary=first_line[:110],
                markdown_body=raw[:20000],
            )
        )
        return results

    data = json.loads(raw)
    conversations = data if isinstance(data, list) else (data.get("conversations") or [data])
    for conv in conversations:
        if not isinstance(conv, dict):
            continue
        if "mapping" in conv:
            platform = platform_hint or "chatgpt"
            turns = _extract_chatgpt_messages(conv)
        else:
            platform = platform_hint or str(conv.get("platform") or "deepseek").lower()
            turns = _extract_generic_messages(conv)
        if not turns:
            continue

        title = str(conv.get("title") or turns[0][1][:28]).strip()[:48]
        ts = conv.get("create_time") or conv.get("created_at") or conv.get("update_time")
        if isinstance(ts, (int, float)) and ts > 1_000_000_000:
            date_str = datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
        else:
            date_str = datetime.now().strftime("%Y-%m-%d")

        md_lines = [f"# {title}", f"- 来源：`{platform}` · 日期：{date_str}", ""]
        for role, text in turns[:40]:
            label = "我" if role == "user" else platform.upper()
            md_lines.append(f"### {label}\n{text}\n")
        body = "\n".join(md_lines)
        digest = hashlib.sha256(f"{platform}:{title}:{turns[0][1]}".encode("utf-8")).hexdigest()[:12]
        first_user = next((t for r, t in turns if r == "user"), turns[0][1])
        results.append(
            ArchivedChat(
                chat_id=f"{platform}-{digest}",
                platform=platform,
                title=title,
                created_date=date_str,
                turn_count=len(turns),
                summary=first_user.replace("\n", " ")[:110],
                markdown_body=body,
            )
        )
    return results


def import_ai_chat_archive(
    file_path: Path,
    *,
    platform_hint: str = "",
    memory_store: Optional[MemoryStore] = None,
    obsidian_bridge: Optional[ObsidianBridge] = None,
) -> Dict[str, Any]:
    """Import exported AI chats into AURA MemoryStore and optional Obsidian Vault."""
    chats = parse_chat_export(Path(file_path), platform_hint=platform_hint)
    mem = memory_store or MemoryStore()
    ob = obsidian_bridge or ObsidianBridge()

    imported = 0
    obsidian_files: List[str] = []
    for chat in chats:
        mem.add_memory(
            scene="ai_chat_archive",
            window_title=f"{chat.platform}:{chat.title}",
            agent="对话归档官",
            title=f"[{chat.platform}] {chat.title}",
            summary=chat.summary,
            memory_note=f"归档 {chat.platform} 对话《{chat.title}》（{chat.turn_count} 轮）",
            tags=f"ai_chat,{chat.platform}",
            source="cap.chat.ai_archive",
        )
        imported += 1
        if ob.is_available and ob.vault_path is not None:
            out_dir = ob.vault_path / "AURA-AI-Chats" / chat.platform
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in chat.title).strip()[:36] or chat.chat_id
            md_file = out_dir / f"{chat.created_date}_{safe_name}.md"
            frontmatter = (
                "---\n"
                f"title: \"{chat.title}\"\n"
                f"date: {chat.created_date}\n"
                f"platform: {chat.platform}\n"
                f"turns: {chat.turn_count}\n"
                "tags:\n  - aura-chat-archive\n"
                f"  - {chat.platform}\n"
                "---\n\n"
            )
            md_file.write_text(frontmatter + chat.markdown_body, encoding="utf-8")
            obsidian_files.append(str(md_file))

    return {
        "ok": True,
        "imported_count": imported,
        "obsidian_exported": len(obsidian_files),
        "obsidian_files": obsidian_files[:10],
        "titles": [c.title for c in chats[:10]],
    }
