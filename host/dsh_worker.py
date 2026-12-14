"""AURA-X5 Live DSH Worker: Real end-to-end task executor bridged to RDK X5 7-inch UI.

Listens directly on RDK X5 WebSocket (`ws://<rdk>:8765`) for `host_command` (`dispatch_dsh` / `search_memory` / `capture_now`):
  1. Receives a task dispatched from the 7-inch touchscreen "收件箱 -> 派活" or PC queue.
  2. Immediately updates 7-inch taskboard to `running` (pet switches to working animation).
  3. Runs real DeepSeek-V3 / DSH execution (uses `DEEPSEEK_API_KEY` from environment; never hardcoded).
  4. Persists the real result into MemoryStore (+ CalendarBridge if a schedule time is detected).
  5. Pushes the real reply card + `done` taskboard status + `task_done` celebration skit back to the 7-inch screen!
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List
import urllib.request
import websockets

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.calendar_bridge import extract_schedule_from_text
from host.memory_store import MemoryStore
from host.paired_client import PairedBoardClient
from host.pc_live_agent import discover_rdk_ws_url


def run_deepseek_or_dsh(prompt: str, use_dsh_cli: bool = False) -> str:
    """Execute user task via DeepSeek-V3 API (fast ~1-2s) or portable `dsh headless`."""
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY environment variable is not set")

    if use_dsh_cli:
        dsh_cmd = REPO_ROOT / "tools" / "node-v24.14.0-win-x64" / "dsh.cmd"
        patch = REPO_ROOT / "apps" / "dsh-profile" / "providers.patch.yml"
        env = dict(os.environ)
        env["PATH"] = f"{dsh_cmd.parent};{env.get('PATH', '')}"
        proc = subprocess.run(
            [str(dsh_cmd), "headless", "--patch", str(patch), prompt],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            env=env,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            return out

    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是运行在 AURA-X5 平台上的 DSH 智能执行助手。"
                    "请直接、务实、清晰地完成用户从 7 寸触控屏派发的任务，回复用简洁中文（不超过 120 字），方便在 7 寸屏阅读。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 220,
        "temperature": 0.4,
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data["choices"][0]["message"]["content"]).strip()


async def run_worker(ws_url: str, use_dsh_cli: bool = False) -> None:
    memory = MemoryStore()
    bridge = PairedBoardClient.from_pairing_file()
    tasks: List[Dict[str, Any]] = []
    print(f"[DSH Worker] Connecting to paired RDK X5 {bridge.endpoint} (read-only WS={ws_url}, DeepSeek key set={bool(os.environ.get('DEEPSEEK_API_KEY'))})...")

    async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
        print("[DSH Worker] Connected! All writes use encrypted paired /api/bridge.")

        async def handle_task(prompt: str) -> None:
            task_id = f"dsh-{int(time.time() * 1000)}"
            entry = {"id": task_id, "title": prompt[:44], "status": "running", "source": "7inch_live"}
            tasks.insert(0, entry)
            del tasks[12:]

            # 1. Immediately push "running" status + working pet state via encrypted paired bridge
            await asyncio.to_thread(bridge.send_bridge, "taskboard_sync", {"tasks": tasks})
            await asyncio.to_thread(
                bridge.send_bridge,
                "pet_state_update",
                {
                    "pet_mood": "working",
                    "turntable": "nod",
                    "status_banner": f"DSH 正在执行：{prompt[:16]}",
                },
            )
            print(f"[DSH Worker] Executing task {task_id}: {prompt}")

            # 2. Execute via DeepSeek-V3 / DSH
            t0 = time.perf_counter()
            try:
                reply = await asyncio.to_thread(run_deepseek_or_dsh, prompt, use_dsh_cli)
                elapsed = round(time.perf_counter() - t0, 2)
                entry["status"] = "done"
                entry["title"] = f"{prompt[:26]} ({elapsed}s)"
                print(f"[DSH Worker] Done {task_id} in {elapsed}s -> {reply[:80]}")
            except Exception as exc:
                entry["status"] = "failed"
                reply = f"执行失败：{type(exc).__name__}: {exc}"
                print(f"[DSH Worker] Error {task_id}: {reply}")

            # 3. Persist into unified MemoryStore
            memory.add_memory(
                scene="dsh_execution",
                window_title="DSH Agent",
                agent="DSH 执行官",
                title=f"完成：{prompt[:22]}",
                summary=reply[:120],
                memory_note=f"任务「{prompt[:24]}」→ {reply[:60]}",
                tags="dsh,deepseek",
                source="dsh_worker",
            )
            sched = extract_schedule_from_text(prompt)
            if sched is not None:
                memory.add_memory(
                    scene="schedule_candidate",
                    window_title="DSH Agent",
                    agent="日程候选（待桌面确认）",
                    title=f"候选日程：{sched['title'][:22]}",
                    summary=f"{sched['date']} {sched['start_time']} · 请在桌面客户端正式日历确认写入",
                    memory_note=f"候选日程 {sched['date']} {sched['start_time']} {sched['title']}",
                    tags="schedule_candidate,dsh",
                    source="dsh_worker",
                )

            # 4. Push real answer card + updated memory + done taskboard via encrypted paired bridge
            await asyncio.to_thread(
                bridge.send_bridge,
                "memory_sync",
                {"memory_journal": [r.to_ui_entry() for r in memory.list_recent(12)]},
            )
            await asyncio.to_thread(
                bridge.send_bridge,
                "proactive_proposal",
                {
                    "evidence_frame_id": task_id,
                    "title": f"任务完成：{prompt[:18]}",
                    "summary": reply[:140],
                    "action_type": "notify_only",
                    "pet_mood": "happy",
                    "window_title": "DeepSeek-V3 · DSH",
                    "provider": "deepseek",
                },
            )
            await asyncio.to_thread(bridge.send_bridge, "taskboard_sync", {"tasks": tasks})

        async for raw in ws:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            mtype = data.get("type")
            if mtype == "host_command":
                cmd = data.get("command")
                if cmd == "dispatch_dsh":
                    prompt = str(data.get("prompt") or "").strip()
                    if prompt:
                        asyncio.create_task(handle_task(prompt))
                elif cmd == "search_memory":
                    q = str(data.get("query") or "")
                    entries = [r.to_ui_entry() for r in memory.search(query=q, limit=15)]
                    await asyncio.to_thread(
                        bridge.send_bridge,
                        "memory_sync",
                        {
                            "memory_journal": entries,
                            "memory_stats": memory.stats(),
                        },
                    )


async def main() -> None:
    parser = argparse.ArgumentParser(description="AURA-X5 Live DSH Task Worker")
    parser.add_argument("--host", default=None, help="RDK X5 IP or ws:// URL")
    parser.add_argument("--dsh-cli", action="store_true", help="Route through full `dsh headless` CLI instead of fast DeepSeek API")
    args = parser.parse_args()

    while True:
        ws_url = discover_rdk_ws_url(args.host)
        try:
            await run_worker(ws_url, use_dsh_cli=args.dsh_cli)
        except Exception as exc:
            print(f"[DSH Worker] Reconnecting to {ws_url} in 3s ({type(exc).__name__}: {exc})...")
            await asyncio.sleep(3.0)


if __name__ == "__main__":
    asyncio.run(main())
