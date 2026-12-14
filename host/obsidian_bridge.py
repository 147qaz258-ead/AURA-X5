"""AURA Platform Capability: Local Obsidian Vault Bridge (`cap.knowledge.obsidian`).

Auto-discovers local Obsidian vaults from `%APPDATA%/obsidian/obsidian.json` (or `AURA_OBSIDIAN_VAULT`),
appends daily AURA memories & confirmed calendar events as Obsidian-native Markdown with YAML frontmatter
and wikilinks (`[[Project]]`), and supports local full-text vault search.
"""
from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional


@dataclass
class ObsidianSearchHit:
    rel_path: str
    title: str
    snippet: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def discover_obsidian_vaults() -> List[Path]:
    """Discover registered Obsidian vaults on the current machine."""
    vaults: List[Path] = []
    env_vault = os.environ.get("AURA_OBSIDIAN_VAULT", "").strip()
    if env_vault:
        p = Path(env_vault)
        if p.exists() and p.is_dir():
            vaults.append(p)

    appdata = os.environ.get("APPDATA", "")
    candidates = [
        Path(appdata) / "obsidian" / "obsidian.json" if appdata else None,
        Path.home() / ".config" / "obsidian" / "obsidian.json",
    ]
    for cfg in candidates:
        if cfg and cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                for v in (data.get("vaults") or {}).values():
                    vp = Path(v.get("path", ""))
                    if vp.exists() and vp.is_dir() and vp not in vaults:
                        vaults.append(vp)
            except (OSError, json.JSONDecodeError):
                continue
    return vaults


class ObsidianBridge:
    """Reads and writes structured AURA notes into a local Obsidian vault."""

    def __init__(self, vault_path: Optional[Path] = None, subfolder: str = "AURA-Daily"):
        if vault_path is not None:
            self.vault_path: Optional[Path] = Path(vault_path)
        else:
            found = discover_obsidian_vaults()
            # Prefer non-sandbox vault with the most user notes (e.g., D:\全新知识库)
            non_sandbox = [v for v in found if "sandbox" not in str(v).lower()]
            candidates = non_sandbox or found
            best = None
            best_score = -1
            for v in candidates:
                try:
                    score = sum(1 for _ in v.iterdir())
                except OSError:
                    score = 0
                if score > best_score:
                    best_score = score
                    best = v
            self.vault_path = best
        self.subfolder = subfolder

    def locate_files(self, query: str, limit: int = 8) -> List[Dict[str, str]]:
        """Lightweight on-demand path locator: returns matching file paths & titles ONLY
        without stuffing bulk raw note contents into agent context."""
        if not self.is_available or self.vault_path is None or not (query or "").strip():
            return []
        q = query.strip().lower()
        hits: List[Dict[str, str]] = []
        for md in self.vault_path.rglob("*.md"):
            if ".obsidian" in md.parts or ".trash" in md.parts:
                continue
            rel = str(md.relative_to(self.vault_path)).replace("\\", "/")
            if q in md.stem.lower() or q in rel.lower():
                hits.append({"title": md.stem, "path": str(md), "rel_path": rel})
                if len(hits) >= limit:
                    break
        return hits

    @property
    def is_available(self) -> bool:
        return self.vault_path is not None and self.vault_path.exists()

    def append_daily_note(
        self,
        *,
        title: str,
        body: str,
        project: str = "AURA-X5",
        tags: Optional[List[str]] = None,
        date_str: Optional[str] = None,
    ) -> Path:
        if not self.is_available or self.vault_path is None:
            raise FileNotFoundError("No local Obsidian vault configured or discovered.")
        day = date_str or time.strftime("%Y-%m-%d")
        now_hm = time.strftime("%H:%M")
        target_dir = self.vault_path / self.subfolder
        target_dir.mkdir(parents=True, exist_ok=True)
        note_path = target_dir / f"{day}.md"

        if not note_path.exists():
            header = (
                "---\n"
                f"date: {day}\n"
                "source: aura-x5\n"
                "tags:\n  - aura-daily\n"
                "---\n\n"
                f"# {day} · AURA 桌面记忆与日程汇总\n\n"
            )
            note_path.write_text(header, encoding="utf-8")

        tag_str = " ".join(f"#{t.lstrip('#')}" for t in (tags or ["aura"]))
        entry = (
            f"## [{now_hm}] {title}\n"
            f"- 关联项目：[[{project}]] · {tag_str}\n"
            f"- 内容：{body}\n\n"
        )
        with note_path.open("a", encoding="utf-8") as f:
            f.write(entry)
        return note_path

    def search_notes(self, query: str, limit: int = 8) -> List[ObsidianSearchHit]:
        if not self.is_available or self.vault_path is None or not (query or "").strip():
            return []
        q = query.strip().lower()
        hits: List[ObsidianSearchHit] = []
        for md in self.vault_path.rglob("*.md"):
            if ".obsidian" in md.parts or ".trash" in md.parts:
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            idx = text.lower().find(q)
            if idx != -1:
                start = max(0, idx - 30)
                end = min(len(text), idx + 90)
                snippet = text[start:end].replace("\n", " ").strip()
                hits.append(
                    ObsidianSearchHit(
                        rel_path=str(md.relative_to(self.vault_path)).replace("\\", "/"),
                        title=md.stem,
                        snippet=snippet,
                    )
                )
                if len(hits) >= limit:
                    break
        return hits
