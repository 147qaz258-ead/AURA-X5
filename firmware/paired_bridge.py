"""Authenticated encrypted host/plugin bridge (`POST /api/bridge`).

Replaces plaintext WebSocket `:8765` writes from PC agents and DSH plugins with
AES-256-GCM envelopes using the paired calendar key, process challenge, timestamp
window, and one-time nonce replay protection.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any, Callable

if __package__:
    from .body_tools import notify_dsh_wake
    from .kiosk_state import mark_pc_seen
else:
    from body_tools import notify_dsh_wake
    from kiosk_state import mark_pc_seen

BRIDGE_REQUEST_AAD = b"aura-bridge-request/1"
BRIDGE_REPLY_AAD = b"aura-bridge-reply/1"
MAX_BRIDGE_BYTES = 2 * 1024 * 1024

ALLOWED_BRIDGE_OPS = (
    "host_heartbeat",
    "memory_sync",
    "taskboard_sync",
    "pet_state_update",
    "edge_ai_telemetry",
    "proactive_proposal",
    "poll_decision",
    "post_action_result",
)


class PairedBridgeService:
    """Processes authenticated bridge operations from paired PC helpers and DSH plugins."""

    def __init__(
        self,
        calendar: Any,
        proposals: Any,
        *,
        state_dict: dict[str, Any],
        core: Any,
        follow_service: Any,
        servo_owner: Any,
        camera_owner: Any = None,
        apply_turntable: Callable[[str], None],
        sync_turntable: Callable[[], None],
        append_history: Callable[[str, str], None],
        schedule_broadcast: Callable[[], None],
    ) -> None:
        self.calendar = calendar
        self.proposals = proposals
        self.state_dict = state_dict
        self.core = core
        self.follow_service = follow_service
        self.servo_owner = servo_owner
        self.camera_owner = camera_owner
        self.apply_turntable = apply_turntable
        self.sync_turntable = sync_turntable
        self.append_history = append_history
        self.schedule_broadcast = schedule_broadcast
        self.seen: dict[bytes, float] = {}
        self.lock = threading.Lock()

    def handle(self, body: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag

        cipher = self.calendar.cipher
        nonce = body[:12]
        try:
            req = json.loads(cipher.decrypt(nonce, body[12:], BRIDGE_REQUEST_AAD))
        except (InvalidTag, UnicodeError, ValueError) as error:
            raise ValueError("invalid bridge request") from error

        with self.lock:
            now = time.time()
            if (
                not isinstance(req, dict)
                or req.get("challenge") != self.calendar.challenge
                or type(req.get("sent_at")) is not int
                or abs(req["sent_at"] - int(now * 1000)) > 120_000
                or not isinstance(req.get("payload"), dict)
            ):
                raise ValueError("invalid bridge envelope")
            self.seen = {k: exp for k, exp in self.seen.items() if exp >= now}
            if nonce in self.seen or len(self.seen) >= 4096:
                raise ValueError("replayed bridge nonce")
            self.seen[nonce] = req["sent_at"] / 1000 + 121
            mark_pc_seen(self.state_dict)
            response = self._dispatch(str(req.get("op") or ""), req["payload"])

        reply_nonce = secrets.token_bytes(12)
        encoded = nonce + json.dumps(response, ensure_ascii=False).encode("utf-8")
        return reply_nonce + cipher.encrypt(reply_nonce, encoded, BRIDGE_REPLY_AAD)

    def _dispatch(self, op: str, data: dict[str, Any]) -> dict[str, Any]:
        if op not in ALLOWED_BRIDGE_OPS:
            raise ValueError(f"unsupported bridge op: {op}")

        if op == "host_heartbeat":
            mark_pc_seen(self.state_dict)
            if isinstance(data.get("window_title"), str):
                self.state_dict["window_title"] = data["window_title"][:120]
            if "privacy_shield" in data:
                self.state_dict["privacy_shield"] = bool(data["privacy_shield"])
            if data.get("preview_b64") and not self.state_dict["privacy_shield"]:
                self.state_dict["preview_b64"] = str(data["preview_b64"])
            if self.state_dict["privacy_shield"]:
                self.state_dict["approval_id"] = None
                self.core.reject_current()
                self.state_dict["preview_b64"] = None
                self.state_dict["status_banner"] = "PRIVACY SHIELD"
                self.state_dict["pet_mood"] = "privacy"
                if self.camera_owner is not None:
                    self.camera_owner.enforce_safety(reason="隐私护盾开启，强制关闭摄像头")
                    self.state_dict["camera_control"] = self.camera_owner.status()
                elif self.follow_service.mode == "auto":
                    self.follow_service.set_mode("idle")
                self.servo_owner.set_angle(145, source="agent", force=True)
            elif self.servo_owner.angle == 145:
                self.servo_owner.center(source="agent", force=True)
            self.sync_turntable()
            self.schedule_broadcast()
            if data.get("window_title") and not self.state_dict["privacy_shield"]:
                notify_dsh_wake("pc_window_heartbeat", source="paired_bridge", payload={"window_title": self.state_dict["window_title"]})
            return {"ok": True, "privacy_shield": bool(self.state_dict["privacy_shield"])}

        if op == "memory_sync":
            if isinstance(data.get("memory_journal"), list):
                self.state_dict["memory_journal"] = data["memory_journal"][:15]
            if isinstance(data.get("memory_stats"), dict):
                self.state_dict["memory_stats"] = data["memory_stats"]
            self.schedule_broadcast()
            return {"ok": True}

        if op == "taskboard_sync":
            tasks = data.get("tasks")
            if isinstance(tasks, list):
                self.state_dict["taskboard"] = tasks[:16]
                if any(str(t.get("status", "")).lower() in ("done", "completed") for t in tasks[:3]):
                    self.state_dict["pet_mood"] = "happy"
                    self.state_dict["active_skit"] = "task_done"
                    self.state_dict["skit_nonce"] = int(self.state_dict.get("skit_nonce", 0)) + 1
            self.schedule_broadcast()
            return {"ok": True, "count": len(self.state_dict.get("taskboard", []))}

        if op == "pet_state_update":
            if self.core.kill_latched:
                return {"ok": False, "error": "kill_switch_latched"}
            if data.get("pet_mood"):
                self.state_dict["pet_mood"] = str(data["pet_mood"])[:32]
            if data.get("turntable"):
                self.apply_turntable(str(data["turntable"]))
            if data.get("status_banner"):
                self.state_dict["status_banner"] = str(data["status_banner"])[:64]
            self.schedule_broadcast()
            return {"ok": True}

        if op == "edge_ai_telemetry":
            edge = dict(self.state_dict.get("edge_ai", {}))
            edge.update({k: v for k, v in data.items() if k != "type"})
            self.state_dict["edge_ai"] = edge
            if isinstance(data.get("user_present"), bool):
                self.state_dict["user_present"] = data["user_present"]
            self.schedule_broadcast()
            return {"ok": True}

        if op == "proactive_proposal":
            if self.core.kill_latched or self.state_dict.get("privacy_shield"):
                return {"ok": False, "error": "blocked_by_safety_or_privacy"}
            mark_pc_seen(self.state_dict)
            sp = data.get("structured_proposal")
            if not isinstance(sp, dict) and data.get("title"):
                sp = {
                    "title": str(data.get("title")),
                    "summary": str(data.get("summary") or ""),
                    "action_type": str(data.get("action_type") or "notify_only"),
                    "action_label": str(data.get("action_label") or "确认执行"),
                    "action_payload": data.get("action_payload") if isinstance(data.get("action_payload"), dict) else {},
                    "provider": str(data.get("provider") or "paired_bridge")[:32],
                }
            with self.proposals.lock:
                engine = self.proposals._ensure_engine_locked()
                res = engine.observe(
                    window_title=str(data.get("window_title") or data.get("title") or "Paired Bridge"),
                    process_name=str(data.get("provider") or "paired_bridge"),
                    text_excerpt=str(data.get("summary") or data.get("title") or ""),
                    source=str(data.get("provider") or "paired_bridge")[:32],
                    force=True,
                    preferred_action=str(data.get("action_type") or ""),
                    structured_proposal=sp if isinstance(sp, dict) else None,
                )
            return res

        if op == "poll_decision":
            pid = str(data.get("proposal_id") or "")
            if not pid:
                raise ValueError("missing proposal_id")
            with self.proposals.lock:
                engine = self.proposals._ensure_engine_locked()
                prop = engine.get_proposal(pid)
            if prop is None:
                return {"ok": False, "error": "proposal_not_found"}
            return {
                "ok": True,
                "proposal_id": prop.id,
                "status": prop.status,
                "approved": prop.status in ("approved", "running_on_board", "executed"),
                "decision": (
                    "approve"
                    if prop.status in ("approved", "running_on_board", "executed")
                    else ("reject" if prop.status == "rejected" else "pending")
                ),
                "approved_by": prop.approved_by,
            }

        if op == "post_action_result":
            pid = str(data.get("proposal_id") or "")
            ok = bool(data.get("post_action_verified", True))
            detail = str(data.get("exec_status") or ("verified" if ok else "failed"))
            if pid:
                with self.proposals.lock:
                    engine = self.proposals._ensure_engine_locked()
                    engine.complete(pid, ok, detail, executor="paired_bridge")
            self.append_history(str(self.state_dict.get("proposal_title") or pid), "VERIFIED" if ok else "FAILED")
            self.schedule_broadcast()
            return {"ok": True}

        raise ValueError("unreachable")


class PairedBridgeHTTP:
    def _bridge_post(self) -> bool:
        if self.path != "/api/bridge":
            return False
        if self.calendar_sync.cipher is None or getattr(self, "paired_bridge", None) is None:
            self._calendar_reply(503)
            return True
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 28 <= size <= MAX_BRIDGE_BYTES or self.headers.get("Content-Type") != "application/octet-stream":
                raise ValueError("invalid bridge envelope")
            self.connection.settimeout(5)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("truncated bridge envelope")
            reply = self.paired_bridge.handle(body)
        except (ValueError, TypeError, OverflowError):
            self._calendar_reply(400)
        except Exception as error:
            print(f"Paired bridge unavailable: {type(error).__name__}", flush=True)
            self._calendar_reply(503)
        else:
            self._calendar_reply(200, reply, "application/octet-stream")
        return True
