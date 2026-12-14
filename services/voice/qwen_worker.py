"""ROS2 bridge to the on-board `hobot_llamacpp` Qwen2.5-1.5B node.

Supports two modes:
  1. `--daemon` (preferred): stays resident in a single child process so `rclpy` only
     initialises once, eliminates per-turn cold start and 2.5s drain overhead, and streams
     every `/tts_text` chunk immediately as NDJSON lines for low-latency sentence TTS.
  2. One-shot CLI (backward compatible): reads one prompt line on stdin and prints one JSON line.

Daemon protocol (NDJSON):
  stdin  -> {"id": "req-1", "prompt": "..."}
  stdout <- {"event": "ready"}
            {"event": "chunk", "id": "req-1", "delta": "..."}
            {"event": "done", "id": "req-1", "ok": true, "text": "...", "chunks": n, "first_token_s": x, "total_s": y}
            (or {"event": "done", "id": "req-1", "ok": false, "error": "..."})
"""
from __future__ import annotations

import argparse
import fcntl
import json
import sys
import time

PROMPT_TOPIC = "/prompt_text"
REPLY_TOPIC = "/tts_text"
LOCK_PATH = "/tmp/aura_qwen_bridge.lock"

STARTUP_DRAIN_QUIET_S = 1.2
STARTUP_DRAIN_MAX_S = 8.0
TURN_DRAIN_S = 0.15
PUNCT_IDLE_END_S = 0.85
IDLE_END_S = 2.6
OVERALL_TIMEOUT_S = 18.0
SENTENCE_ENDINGS = ("。", "！", "？", "!", "?", "…", "\n")


def _wait_for_node(rclpy, node, timeout_s: float = 8.0) -> None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        rclpy.spin_once(node, timeout_sec=0.1)
        if node.count_publishers(REPLY_TOPIC) > 0 or node.count_subscribers(PROMPT_TOPIC) > 0:
            return
    raise RuntimeError("hobot_llamacpp node not discovered")


def _drain(rclpy, node, chunks: list, quiet_s: float, max_s: float) -> None:
    t0 = time.monotonic()
    last_seen = t0
    while time.monotonic() - t0 < max_s:
        rclpy.spin_once(node, timeout_sec=0.05)
        if chunks:
            last_seen = time.monotonic()
            chunks.clear()
        if time.monotonic() - last_seen >= quiet_s:
            break
    chunks.clear()


def _ask_turn(rclpy, node, pub, String, chunks: list, prompt: str, req_id: str | None, stream: bool) -> dict:
    # Brief drain to discard any stray tail from an earlier interrupted turn.
    _drain(rclpy, node, chunks, TURN_DRAIN_S, 1.5)

    msg = String()
    msg.data = prompt
    pub.publish(msg)
    t_send = time.monotonic()
    collected: list[str] = []
    first_token_s = 0.0
    last_chunk_t = 0.0

    while time.monotonic() - t_send < OVERALL_TIMEOUT_S:
        rclpy.spin_once(node, timeout_sec=0.04)
        if chunks:
            now = time.monotonic()
            for _, piece in chunks:
                if not piece:
                    continue
                if not collected:
                    first_token_s = now - t_send
                collected.append(piece)
                last_chunk_t = now
                if stream:
                    print(
                        json.dumps({"event": "chunk", "id": req_id, "delta": piece}, ensure_ascii=False),
                        flush=True,
                    )
            chunks.clear()

        if collected:
            idle = time.monotonic() - last_chunk_t
            tail = "".join(collected).rstrip()
            end_limit = PUNCT_IDLE_END_S if tail.endswith(SENTENCE_ENDINGS) else IDLE_END_S
            if idle >= end_limit:
                break

    if not collected:
        return {"ok": False, "error": "no reply from hobot_llamacpp"}

    text = "".join(collected).strip()
    return {
        "ok": True,
        "text": text,
        "chunks": len(collected),
        "first_token_s": round(first_token_s, 2),
        "total_s": round(max(0.0, last_chunk_t - t_send), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--daemon", action="store_true", help="Stay resident and serve NDJSON requests")
    args = parser.parse_args()

    try:
        import rclpy
        from rclpy.node import Node
        from std_msgs.msg import String
    except Exception as exc:  # noqa: BLE001
        err = {"ok": False, "error": f"rclpy import failed: {exc}"}
        if args.daemon:
            err["event"] = "error"
        print(json.dumps(err, ensure_ascii=False), flush=True)
        return 1

    lock_fh = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        err = {"ok": False, "error": "another qwen bridge already holds the lock"}
        if args.daemon:
            err["event"] = "error"
        print(json.dumps(err, ensure_ascii=False), flush=True)
        return 1

    rclpy.init()
    node = Node("aura_qwen_bridge")
    chunks: list[tuple[float, str]] = []
    node.create_subscription(String, REPLY_TOPIC, lambda m: chunks.append((time.monotonic(), m.data)), 32)
    pub = node.create_publisher(String, PROMPT_TOPIC, 10)

    try:
        _wait_for_node(rclpy, node)
        _drain(rclpy, node, chunks, STARTUP_DRAIN_QUIET_S, STARTUP_DRAIN_MAX_S)

        if not args.daemon:
            prompt = sys.stdin.readline().strip()
            if not prompt:
                print(json.dumps({"ok": False, "error": "empty prompt"}), flush=True)
                return 1
            res = _ask_turn(rclpy, node, pub, String, chunks, prompt, None, stream=False)
            print(json.dumps(res, ensure_ascii=False), flush=True)
            return 0 if res.get("ok") else 1

        print(json.dumps({"event": "ready"}, ensure_ascii=False), flush=True)
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                req_id = str(req.get("id") or "")
                prompt = str(req.get("prompt") or "").strip()
            except json.JSONDecodeError:
                req_id = ""
                prompt = line
            if not prompt:
                print(json.dumps({"event": "done", "id": req_id, "ok": False, "error": "empty prompt"}), flush=True)
                continue
            res = _ask_turn(rclpy, node, pub, String, chunks, prompt, req_id, stream=True)
            print(json.dumps({"event": "done", "id": req_id, **res}, ensure_ascii=False), flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        err = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if args.daemon:
            err["event"] = "error"
        print(json.dumps(err, ensure_ascii=False), flush=True)
        return 1
    finally:
        try:
            node.destroy_node()
            rclpy.shutdown()
        except Exception:  # noqa: BLE001
            pass
        fcntl.flock(lock_fh, fcntl.LOCK_UN)
        lock_fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
