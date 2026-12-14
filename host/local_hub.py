"""AURA Platform Local Unified Hub (PC Standalone & Hardware-Bridge Server).

Allows full local development, preview, and `apps/desktop-console` integration even when
the RDK X5 board is powered off:
  - Serves the 7-inch frameless anime UI at `http://127.0.0.1:18080/`
  - Exposes local JSON REST API at `/api/status`, `/api/calendar`, `/api/memory`, `/api/skit`
  - Hosts WebSocket bus on `ws://127.0.0.1:8765` backed by real CalendarBridge + MemoryStore + ObsidianBridge
"""
import asyncio
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, Set
from urllib.parse import parse_qs, urlparse
import websockets

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.calendar_bridge import CalendarBridge, extract_schedule_from_text
from host.memory_store import MemoryStore
from host.obsidian_bridge import ObsidianBridge
from host.proactive_engine import queue_dsh_dispatch

UI_DIR = ROOT / "ui_web"


class LocalAuraHubState:
    """In-process unified hub state shared between HTTP API and WebSocket clients."""

    def __init__(self, memory_dir: Path = None, calendar_db: Path = None):
        self.memory = MemoryStore(memory_dir)
        self.calendar = CalendarBridge(calendar_db, read_only=True)
        self.obsidian = ObsidianBridge()
        self.clients: Set[Any] = set()
        self.state: Dict[str, Any] = {
            "type": "ui_state",
            "connected_pc": True,
            "window_title": "AURA 本地桌面控制台",
            "proposal_title": "早安，AURA 本地一体化中枢已就绪",
            "proposal_summary": "无需等待开发板在线，你现在可以直接在本地体验日程搬运、记忆检索、DSH 派活与二次元物理演出。",
            "action_type": "standby",
            "status_banner": "LOCAL HUB READY",
            "privacy_shield": False,
            "bpu_model": "PC-Local-Hub (RDK 离线模拟)",
            "bpu_ms": 14.9,
            "bpu_fps": 67.1,
            "soc_temp_c": 46.5,
            "turntable_angle": 90,
            "turntable_connected": False,
            "active_skit": "idle",
            "skit_nonce": 0,
            "preview_b64": None,
            "memory_journal": [r.to_ui_entry() for r in self.memory.list_recent(12)],
            "memory_stats": self.memory.stats(),
            "calendar_events": [e.to_dict() for e in self.calendar.list_upcoming(limit=12)],
            "taskboard": [],
            "edge_ai": {
                "pose_status": "本地模式 · 50.8 FPS",
                "voice_emotion": "SenseVoice 就绪",
                "local_llm_ready": True,
            },
            "obsidian_available": self.obsidian.is_available,
            "obsidian_vault": str(self.obsidian.vault_path) if self.obsidian.vault_path else "",
        }

    def refresh_collections(self) -> None:
        self.state["memory_journal"] = [r.to_ui_entry() for r in self.memory.list_recent(12)]
        self.state["memory_stats"] = self.memory.stats()
        self.state["calendar_events"] = [e.to_dict() for e in self.calendar.list_upcoming(limit=12)]

    def trigger_skit(self, skit_name: str, title: str = "", summary: str = "") -> Dict[str, Any]:
        self.state["active_skit"] = skit_name
        self.state["skit_nonce"] = int(self.state.get("skit_nonce", 0)) + 1
        if title:
            self.state["proposal_title"] = title
        if summary:
            self.state["proposal_summary"] = summary
        return self.state

    def add_calendar_from_text(self, text: str) -> Dict[str, Any]:
        extracted = extract_schedule_from_text(text) or {
            "date": time.strftime("%Y-%m-%d"),
            "start_time": time.strftime("%H:%M"),
            "title": text[:36] or "新日程",
            "summary": text[:120],
        }
        self.refresh_collections()
        self.trigger_skit(
            "calendar_deliver",
            title=f"候选日程：{extracted['title']}",
            summary=f"识别到 {extracted['date']} {extracted['start_time']}，旧日历库已只读归档，请在桌面端正式日历确认写入",
        )
        return {
            **extracted,
            "official_written": False,
            "review_required": True,
            "message": "旧版日历库已只读归档，请通过桌面客户端正式日历确认写入",
        }


def build_http_handler(hub: LocalAuraHubState, loop: asyncio.AbstractEventLoop):
    class HubHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(UI_DIR), **kwargs)

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_OPTIONS(self):
            self._send_json({"ok": True})

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/api/status":
                hub.refresh_collections()
                self._send_json({"ok": True, "state": hub.state})
                return
            if parsed.path == "/api/calendar":
                self._send_json({"ok": True, "events": [e.to_dict() for e in hub.calendar.list_upcoming(limit=20)]})
                return
            if parsed.path == "/api/memory":
                qs = parse_qs(parsed.query)
                q = (qs.get("q") or [""])[0]
                self._send_json({
                    "ok": True,
                    "memories": [r.to_ui_entry() for r in hub.memory.search(query=q, limit=20)],
                    "stats": hub.memory.stats(),
                })
                return
            super().do_GET()

        def do_POST(self):
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json({"ok": False, "error": "invalid_json"}, 400)
                return

            if parsed.path == "/api/calendar":
                text = str(body.get("text") or body.get("title") or "").strip()
                if not text:
                    self._send_json({"ok": False, "error": "missing_text"}, 400)
                    return
                ev = hub.add_calendar_from_text(text)
                asyncio.run_coroutine_threadsafe(_broadcast(hub), loop)
                self._send_json({"ok": True, "event": ev})
                return
            if parsed.path == "/api/skit":
                skit = str(body.get("skit") or "task_done")
                hub.trigger_skit(skit, title=str(body.get("title") or ""), summary=str(body.get("summary") or ""))
                asyncio.run_coroutine_threadsafe(_broadcast(hub), loop)
                self._send_json({"ok": True, "skit": skit})
                return
            self._send_json({"ok": False, "error": "not_found"}, 404)

    return HubHandler


async def _broadcast(hub: LocalAuraHubState) -> None:
    if not hub.clients:
        return
    payload = json.dumps(hub.state, ensure_ascii=False)
    await asyncio.gather(*(c.send(payload) for c in list(hub.clients)), return_exceptions=True)


async def run_local_hub(http_port: int = 18080, ws_port: int = 8765) -> None:
    hub = LocalAuraHubState()
    loop = asyncio.get_running_loop()
    handler_cls = build_http_handler(hub, loop)
    srv = ThreadingHTTPServer(("127.0.0.1", http_port), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    async def ws_handler(websocket):
        hub.clients.add(websocket)
        hub.refresh_collections()
        await websocket.send(json.dumps(hub.state, ensure_ascii=False))
        try:
            async for raw in websocket:
                data = json.loads(raw)
                mtype = data.get("type")
                if mtype == "ui_command":
                    cmd = data.get("command", "")
                    if cmd == "calendar_month":
                        payload = hub.calendar.month_message(str(data.get("query") or ""))
                        await websocket.send(json.dumps(payload, ensure_ascii=False))
                        continue
                    if cmd == "toggle_privacy":
                        hub.state["privacy_shield"] = not hub.state["privacy_shield"]
                    elif cmd == "dispatch_dsh":
                        prompt = str(data.get("prompt") or "整理今日工作记忆")
                        rec = queue_dsh_dispatch(prompt)
                        tb = list(hub.state.get("taskboard", []))
                        tb.insert(0, {"id": rec["task_id"], "title": prompt[:48], "status": "queued"})
                        hub.state["taskboard"] = tb[:16]
                    elif cmd == "search_memory":
                        q = str(data.get("query") or "")
                        hub.state["memory_journal"] = [r.to_ui_entry() for r in hub.memory.search(query=q, limit=15)]
                    elif cmd in ("turntable_left", "turntable_right", "turntable_center", "turntable_nod", "turntable_privacy"):
                        ang_map = {"turntable_left": 55, "turntable_center": 90, "turntable_right": 125, "turntable_nod": 90, "turntable_privacy": 145}
                        hub.state["turntable_angle"] = ang_map[cmd]
                    await _broadcast(hub)
                elif mtype == "ui_decision":
                    dec = data.get("decision")
                    hub.state["status_banner"] = "APPROVED" if dec == "approve" else "REJECTED"
                    await _broadcast(hub)
        finally:
            hub.clients.discard(websocket)

    print(f"AURA Local Hub ready -> UI: http://127.0.0.1:{http_port}/ | WS: ws://127.0.0.1:{ws_port}")
    async with websockets.serve(ws_handler, "127.0.0.1", ws_port):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(run_local_hub())
