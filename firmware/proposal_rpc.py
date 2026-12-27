"""Authenticated PC proposal operations. Never accept unauthenticated JSON actions."""
import json
import os
import secrets
import threading
import time

if __package__:
    from .body_tools import notify_dsh_wake, probe_resident_dsh_health
    from .proactive_engine import ProactiveEngine
else:
    from body_tools import notify_dsh_wake, probe_resident_dsh_health
    from proactive_engine import ProactiveEngine

REQUEST = b"aura-proposal-request/1"
REPLY = b"aura-proposal-reply/1"
PROPOSAL_OPS = ("list", "observe", "edit", "decision", "complete")


class ProposalService:
    def __init__(self, calendar, blocked, *, on_update=None, analyzer=None, on_pc_activity=None):
        self.calendar = calendar
        self.blocked = blocked
        self.on_update = on_update
        self.analyzer = analyzer
        self.on_pc_activity = on_pc_activity
        self.engine = None
        self.seen = {}
        self.lock = threading.Lock()

    def set_analyzer(self, analyzer) -> None:
        with self.lock:
            self.analyzer = analyzer
            if self.engine is not None:
                self.engine.analyzer = analyzer

    def _ensure_engine_locked(self):
        if self.engine is None:
            self.engine = ProactiveEngine(
                store_path=self.calendar.directory / "proposals.enc",
                storage_cipher=self.calendar.cipher,
                on_update=self.on_update,
                analyzer=self.analyzer,
            )
        return self.engine

    def decide_local(self, decision: str, proposal_id: str, approved_by: str = "touch_7inch"):
        """Approve or reject a paired proposal from the on-device touchscreen."""
        with self.lock:
            if self.calendar.cipher is None or self.blocked():
                return {"ok": False, "error": "设备已暂停处理提案"}
            engine = self._ensure_engine_locked()
            return engine.decide(decision, proposal_id, approved_by=approved_by)

    def observe_internal(
        self,
        *,
        window_title: str = "",
        process_name: str = "",
        text_excerpt: str = "",
        source: str = "orchestrator_delegate",
        force: bool = True,
        preferred_action: str = "",
    ):
        """Thread-safe in-process observation entrypoint for on-board orchestrator delegation."""
        with self.lock:
            if self.blocked():
                return {"ok": False, "error": "设备当前处于隐私保护或急停状态，已暂停生成提案"}
            engine = self._ensure_engine_locked()
            return engine.observe(
                window_title=window_title,
                process_name=process_name,
                text_excerpt=text_excerpt,
                source=source,
                force=force,
                preferred_action=preferred_action,
            )

    def handle(self, body):
        from cryptography.exceptions import InvalidTag

        cipher = self.calendar.cipher
        nonce = body[:12]
        try:
            request = json.loads(cipher.decrypt(nonce, body[12:], REQUEST))
        except InvalidTag as error:
            raise ValueError("invalid request") from error
        with self.lock:
            now = time.time()
            if (not isinstance(request, dict) or request.get("challenge") != self.calendar.challenge
                    or type(request.get("sent_at")) is not int
                    or abs(request["sent_at"] - int(now * 1000)) > 120_000
                    or not isinstance(request.get("args"), dict)):
                raise ValueError("invalid request")
            self.seen = {key: expiry for key, expiry in self.seen.items() if expiry >= now}
            if nonce in self.seen or len(self.seen) >= 4096:
                raise ValueError("invalid request nonce")
            self.seen[nonce] = request["sent_at"] / 1000 + 121
            if self.blocked():
                response = {"ok": False, "error": "设备已暂停处理提案"}
            else:
                self._ensure_engine_locked()
                response = self.dispatch(request.get("op"), request["args"])
        if self.on_pc_activity is not None:
            try:
                self.on_pc_activity()
            except Exception:
                pass
        reply_nonce = secrets.token_bytes(12)
        payload = nonce + json.dumps(response, ensure_ascii=False).encode()
        return reply_nonce + cipher.encrypt(reply_nonce, payload, REPLY)

    def dispatch(self, op, args):
        if op not in PROPOSAL_OPS:
            raise ValueError("unknown operation")
        engine = self.engine
        if op == "list":
            proposals = engine.list_proposals(limit=40)
            return {"ok": True, "proposals": proposals,
                    "pending": next((p for p in proposals if p["status"] == "pending_approval"), None),
                    "board_dsh_active": probe_resident_dsh_health(engine.dsh_wake_url)}
        if op == "observe":
            sp = args.get("structured_proposal")
            notify_dsh_wake(
                "proposal_observed",
                source="proposal_rpc",
                payload={
                    "window_title": str(args.get("window_title") or "")[:120],
                    "process_name": str(args.get("process_name") or "")[:64],
                    "source": str(args.get("source") or "pc_panel")[:32],
                },
                wake_url=engine.dsh_wake_url,
            )
            return engine.observe(window_title=args.get("window_title", ""),
                                  process_name=args.get("process_name", ""),
                                  text_excerpt=args.get("text_excerpt", ""),
                                  source=args.get("source", "pc_panel"),
                                  force=args.get("force") is True,
                                  preferred_action=args.get("preferred_action", ""),
                                  structured_proposal=sp if isinstance(sp, dict) else None)
        pid = args.get("proposal_id")
        if not isinstance(pid, str) or not pid:
            raise ValueError("missing proposal id")
        if op == "edit":
            payload = args.get("action_payload")
            if not isinstance(payload, dict):
                raise ValueError("missing action_payload")
            return engine.update_proposal(pid, payload)
        if op == "decision":
            return engine.decide(args.get("decision"), pid, approved_by="pc_panel")
        if op == "complete" and type(args.get("ok")) is bool:
            return engine.complete(pid, args["ok"], str(args.get("result_text") or ""))
        raise ValueError("unknown operation")


class ProposalHTTP:
    def _proposal_post(self):
        if self.path != "/api/proactive":
            return False
        if self.calendar_sync.cipher is None:
            self._calendar_reply(503)
            return True
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 28 <= size <= 65536 or self.headers.get("Content-Type") != "application/octet-stream":
                raise ValueError("invalid envelope")
            self.connection.settimeout(4)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("truncated envelope")
            reply = self.proposals.handle(body)
        except (ValueError, TypeError, OverflowError):
            self._calendar_reply(400)
        except Exception as error:
            print(f"Proposal service unavailable: {type(error).__name__}", flush=True)
            self._calendar_reply(503)
        else:
            self._calendar_reply(200, reply, "application/octet-stream")
        return True
