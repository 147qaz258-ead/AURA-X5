"""Thin, Stateless, Strictly-Typed Body Hardware Atomic Tools for AURA-X5.

Exposes exactly 4 atomic hardware tools (<= 5 cap) for the board-resident `dsh`
central brain:
  1. `read_body_context` : Read objective sensor, screen, calendar, and memory snapshot.
  2. `screen_surface`    : Render an ACTION_CARD, record a quiet TIMELINE_NOTE, or return to STANDBY.
  3. `body_feedback`     : Execute physical servo / embodied display posture feedback.
  4. `sleep_silent`      : Explicitly stay silent for the current wakeup.

Zero semantic importance scoring, zero mood heuristics, and zero parallel LLM routing
live in this module. All safety guardrails delegate to `PhysicalSafetyBelt` and every
invocation/decision is persisted in `BlackboxTraceLogger` keyed by `trace_id`.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse
import urllib.request

if __package__:
    from .agent_core import ActionProposal
    from .blackbox_trace import BlackboxTraceLogger, _local_tz, new_trace_id
    from .body_safety_belt import (
        ALLOWED_CARD_ACTION_TYPES,
        ALLOWED_EXPRESSIONS,
        ALLOWED_SERVO_MOTIONS,
        MAX_ACTION_CARD_BUTTONS,
        MICRO_DECISION_INTENTS,
        PhysicalSafetyBelt,
        SCREEN_SURFACE_MODES,
        SERVO_MAX_DEG,
        SERVO_MAX_DELTA_DEG,
        SERVO_MIN_DEG,
        SchemaValidationError,
        validate_body_feedback_args,
        validate_read_context_args,
        validate_screen_surface_args,
        validate_sleep_silent_args,
    )
    from .kiosk_state import append_memory, display_proposal, reset_kiosk_to_standby
else:
    from agent_core import ActionProposal
    from blackbox_trace import BlackboxTraceLogger, _local_tz, new_trace_id
    from body_safety_belt import (
        ALLOWED_CARD_ACTION_TYPES,
        ALLOWED_EXPRESSIONS,
        ALLOWED_SERVO_MOTIONS,
        MAX_ACTION_CARD_BUTTONS,
        MICRO_DECISION_INTENTS,
        PhysicalSafetyBelt,
        SCREEN_SURFACE_MODES,
        SERVO_MAX_DEG,
        SERVO_MAX_DELTA_DEG,
        SERVO_MIN_DEG,
        SchemaValidationError,
        validate_body_feedback_args,
        validate_read_context_args,
        validate_screen_surface_args,
        validate_sleep_silent_args,
    )
    from kiosk_state import append_memory, display_proposal, reset_kiosk_to_standby


BODY_TOOL_NAMES = (
    "read_body_context",
    "screen_surface",
    "body_feedback",
    "sleep_silent",
)


BODY_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "read_body_context",
        "description": "Read objective board state, sensor readings, screen status, safety budget, calendar, and recent memory context.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "trace_id": {"type": "string", "maxLength": 64},
                "include_memories": {"type": "boolean", "default": True},
                "memory_query": {"type": "string", "maxLength": 80, "default": ""},
                "memory_limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
        },
    },
    {
        "name": "screen_surface",
        "description": "Control the 7-inch companion screen under the finite output protocol: render ACTION_CARD (title + 1-sentence reason + <=3 buttons), silently log TIMELINE_NOTE, or switch back to STANDBY.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["mode"],
            "properties": {
                "mode": {"type": "string", "enum": list(SCREEN_SURFACE_MODES)},
                "trace_id": {"type": "string", "maxLength": 64},
                "title": {"type": "string", "minLength": 1, "maxLength": 48},
                "reason": {"type": "string", "minLength": 1, "maxLength": 140},
                "note": {"type": "string", "minLength": 1, "maxLength": 240},
                "source": {"type": "string", "minLength": 1, "maxLength": 32},
                "action_type": {"type": "string", "enum": list(ALLOWED_CARD_ACTION_TYPES)},
                "action_payload": {"type": "object"},
                "ttl_s": {"type": "number", "minimum": 5.0, "maximum": 120.0},
                "buttons": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_ACTION_CARD_BUTTONS,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "label", "intent"],
                        "properties": {
                            "id": {"type": "string", "minLength": 1, "maxLength": 24},
                            "label": {"type": "string", "minLength": 1, "maxLength": 16},
                            "intent": {"type": "string", "enum": list(MICRO_DECISION_INTENTS)},
                        },
                    },
                },
            },
        },
    },
    {
        "name": "body_feedback",
        "description": "Execute physical servo movement or embodied display posture feedback through the hardware safety gate.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "trace_id": {"type": "string", "maxLength": 64},
                "servo_angle": {"type": "number", "minimum": SERVO_MIN_DEG, "maximum": SERVO_MAX_DEG},
                "servo_delta_deg": {
                    "type": "number",
                    "minimum": -SERVO_MAX_DELTA_DEG,
                    "maximum": SERVO_MAX_DELTA_DEG,
                },
                "servo_motion": {"type": "string", "enum": list(ALLOWED_SERVO_MOTIONS)},
                "expression": {"type": "string", "enum": list(ALLOWED_EXPRESSIONS)},
            },
        },
    },
    {
        "name": "sleep_silent",
        "description": "Explicitly keep the companion quiet for this wakeup and persist a SILENT decision in the blackbox trajectory.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["trace_id", "reason"],
            "properties": {
                "trace_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "reason": {"type": "string", "minLength": 1, "maxLength": 120},
                "next_check_hint_s": {"type": "number", "minimum": 5.0, "maximum": 3600.0},
            },
        },
    },
)


class BodyAtomicTools:
    """Stateless hardware tool dispatcher guarded by PhysicalSafetyBelt + BlackboxTraceLogger."""

    def __init__(
        self,
        *,
        core: Any,
        state_dict: dict[str, Any],
        safety_belt: PhysicalSafetyBelt,
        trace_logger: BlackboxTraceLogger,
        context_reader: Optional[Callable[[str, int, bool], dict[str, Any]]] = None,
        servo_executor: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
        expression_executor: Optional[Callable[[str], dict[str, Any]]] = None,
        timeline_note_writer: Optional[Callable[[str, str, str], dict[str, Any]]] = None,
        on_screen_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        self.core = core
        self.state_dict = state_dict
        self.safety_belt = safety_belt
        self.trace_logger = trace_logger
        self._context_reader = context_reader
        self._servo_executor = servo_executor
        self._expression_executor = expression_executor
        self._timeline_note_writer = timeline_note_writer
        self._on_screen_changed = on_screen_changed

    def list_tools(self) -> list[dict[str, Any]]:
        return [json.loads(json.dumps(spec)) for spec in BODY_TOOL_SCHEMAS]

    def _notify_screen(self) -> None:
        if self._on_screen_changed is not None:
            self._on_screen_changed()

    def _summarize_recent_interactions(self, limit: int = 8) -> list[dict[str, Any]]:
        """Extract compact recent brain decisions and user feedback so the brain remembers dismiss/snooze."""
        summary: list[dict[str, Any]] = []
        for trace in self.trace_logger.list_traces(limit=limit):
            decision = trace.get("brain_decision")
            feedback = trace.get("user_feedback")
            if not isinstance(decision, dict) and not isinstance(feedback, dict):
                continue
            item: dict[str, Any] = {
                "trace_id": trace.get("trace_id"),
                "timestamp": trace.get("timestamp"),
            }
            if isinstance(decision, dict):
                item["decision_kind"] = decision.get("kind")
                if decision.get("title"):
                    item["title"] = decision.get("title")
                if decision.get("reason"):
                    item["reason"] = decision.get("reason")
            if isinstance(feedback, dict):
                item["user_feedback"] = {
                    "feedback": feedback.get("feedback"),
                    "actor": feedback.get("actor"),
                    "button_id": feedback.get("button_id"),
                    "timestamp": feedback.get("timestamp"),
                }
            summary.append(item)
        return summary

    def _build_default_context(self, query: str, limit: int, include_memories: bool) -> dict[str, Any]:
        privacy = bool(self.state_dict.get("privacy_shield"))
        kill_latched = bool(getattr(self.core, "kill_latched", False)) or bool(self.state_dict.get("kill_latched"))
        active_prop = self.core.current_proposal() if self.core is not None else None
        raw_ctx: dict[str, Any] = {}
        if self._context_reader is not None:
            raw_ctx = dict(self._context_reader(query, limit, include_memories) or {})

        sensors = dict(raw_ctx.get("sensors") or {})
        sensors.setdefault("user_present", self.state_dict.get("user_present"))
        sensors.setdefault("soc_temp_c", self.state_dict.get("soc_temp_c"))
        sensors.setdefault("turntable_angle", self.state_dict.get("turntable_angle"))
        sensors.setdefault("connected_pc", bool(self.state_dict.get("connected_pc")))
        sensors.setdefault("camera_streaming", bool((self.state_dict.get("camera_control") or {}).get("streaming", False)))
        sensors.setdefault("follow_mode", (self.state_dict.get("face_follow") or {}).get("mode", "idle"))

        desktop = dict(raw_ctx.get("desktop") or {})
        desktop.setdefault("window_title", str(self.state_dict.get("window_title") or ""))

        calendar = dict(raw_ctx.get("calendar") or {})
        calendar.setdefault("online", False)
        calendar.setdefault("stale", False)
        calendar.setdefault("today_events", [])

        memories = list(raw_ctx.get("memories") or []) if include_memories else []
        recent_interactions = [] if privacy else self._summarize_recent_interactions(limit=8)

        if privacy:
            desktop["window_title"] = ""
            calendar["today_events"] = []
            memories = []

        return {
            "timestamp": raw_ctx.get("timestamp") or self.trace_logger._clock_iso(),
            "safety": {
                "kill_latched": kill_latched,
                "privacy_shield": privacy,
                "active_card_present": active_prop is not None and bool(self.state_dict.get("approval_id")),
                "card_budget": self.safety_belt.budget_snapshot(),
            },
            "sensors": sensors,
            "desktop": desktop,
            "calendar": calendar,
            "memories": memories[:limit] if include_memories else [],
            "recent_interactions": recent_interactions,
            "screen": {
                "mode": "action_card" if self.state_dict.get("approval_id") else "standby",
                "active_proposal_id": self.state_dict.get("proposal_id"),
                "active_trace_id": self.state_dict.get("active_trace_id"),
            },
        }

    def invoke(self, tool_name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        name = str(tool_name or "").strip()
        if name not in BODY_TOOL_NAMES:
            raise SchemaValidationError(f"unknown body tool: {name}")
        raw_args = {} if arguments is None else arguments
        if not isinstance(raw_args, dict):
            raise SchemaValidationError(f"{name} arguments must be an object")

        if name == "read_body_context":
            return self._invoke_read_context(raw_args)
        if name == "screen_surface":
            return self._invoke_screen_surface(raw_args)
        if name == "body_feedback":
            return self._invoke_body_feedback(raw_args)
        return self._invoke_sleep_silent(raw_args)

    def _invoke_read_context(self, raw_args: dict[str, Any]) -> dict[str, Any]:
        args = validate_read_context_args(raw_args)
        t0 = time.perf_counter()
        trace_id = args["trace_id"] or new_trace_id()
        snapshot = self._build_default_context(
            args["memory_query"], args["memory_limit"], args["include_memories"]
        )
        duration_ms = (time.perf_counter() - t0) * 1000.0
        result = {"ok": True, "trace_id": trace_id, "context": snapshot}
        self.trace_logger.start_trace(trace_id=trace_id, context_snapshot=snapshot)
        self.trace_logger.record_tool_call(
            trace_id,
            tool="read_body_context",
            arguments=args,
            result={"ok": True, "trace_id": trace_id},
            duration_ms=duration_ms,
        )
        return result

    def _invoke_screen_surface(self, raw_args: dict[str, Any]) -> dict[str, Any]:
        args = validate_screen_surface_args(raw_args)
        t0 = time.perf_counter()
        mode = args["mode"]
        trace_id = args.get("trace_id") or ""

        if mode == "STANDBY":
            reset_kiosk_to_standby(self.core, self.state_dict)
            self._notify_screen()
            result = {
                "ok": True,
                "mode": "STANDBY",
                "trace_id": trace_id or None,
                "reason": args["reason"],
            }
            if trace_id:
                self.trace_logger.record_tool_call(
                    trace_id,
                    tool="screen_surface",
                    arguments=args,
                    result=result,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
            return result

        if mode == "TIMELINE_NOTE":
            blocked = self.safety_belt.check_hardware_write(block_in_privacy=True)
            if blocked is not None:
                self.trace_logger.record_tool_call(
                    trace_id,
                    tool="screen_surface",
                    arguments=args,
                    result=blocked,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
                return {**blocked, "mode": "TIMELINE_NOTE", "trace_id": trace_id}
            try:
                writer_res: dict[str, Any] = {"ok": True}
                if self._timeline_note_writer is not None:
                    writer_res = dict(
                        self._timeline_note_writer(args["title"], args["note"], args["source"]) or {"ok": True}
                    )
                append_memory(self.state_dict, args["source"], f"{args['title']}: {args['note']}", scene="timeline")
                self.safety_belt.record_success()
            except Exception as exc:
                fuse = self.safety_belt.record_failure()
                err = {
                    "ok": False,
                    "blocked": bool(fuse["circuit_open"]),
                    "error": f"{type(exc).__name__}: {exc}",
                    "mode": "TIMELINE_NOTE",
                    "trace_id": trace_id,
                }
                self.trace_logger.record_tool_call(
                    trace_id,
                    tool="screen_surface",
                    arguments=args,
                    result=err,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
                return err

            result = {
                "ok": bool(writer_res.get("ok", True)),
                "mode": "TIMELINE_NOTE",
                "trace_id": trace_id,
                "title": args["title"],
                "note": args["note"],
                "source": args["source"],
            }
            if writer_res.get("note_id"):
                result["note_id"] = writer_res["note_id"]
            if writer_res.get("path"):
                result["persisted_path"] = writer_res["path"]
            self.trace_logger.record_decision(
                trace_id,
                {
                    "kind": "TIMELINE_NOTE",
                    "title": args["title"],
                    "note": args["note"],
                    "source": args["source"],
                },
            )
            self.trace_logger.record_tool_call(
                trace_id,
                tool="screen_surface",
                arguments=args,
                result=result,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            self._notify_screen()
            return result

        # mode == "ACTION_CARD"
        blocked = self.safety_belt.try_acquire_card_slot()
        if blocked is not None:
            out = {**blocked, "mode": "ACTION_CARD", "trace_id": trace_id}
            self.trace_logger.record_tool_call(
                trace_id,
                tool="screen_surface",
                arguments=args,
                result=out,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return out

        proposal_id = f"card-{int(time.time())}-{secrets.token_hex(4)}"
        primary_accept = next((b for b in args["buttons"] if b["intent"] == "accept"), args["buttons"][0])
        try:
            self.state_dict["action_type"] = args["action_type"]
            self.state_dict["action_label"] = primary_accept["label"]
            self.state_dict["provider"] = "dsh_central_brain"
            self.state_dict["evidence_frame_id"] = trace_id
            card = ActionProposal(
                proposal_id=proposal_id,
                title=args["title"],
                summary=args["reason"],
                hid_actions=[],
                evidence_frame_id=trace_id,
            )
            display_proposal(
                self.core,
                self.state_dict,
                card,
                voice_task=False,
                proposal_source="dsh_action_card",
                snooze_ttl_s=args["ttl_s"],
                trace_id=trace_id,
                card_buttons=args["buttons"],
            )
            self._notify_screen()
            self.safety_belt.record_success()
        except Exception as exc:
            fuse = self.safety_belt.record_failure()
            err = {
                "ok": False,
                "blocked": bool(fuse["circuit_open"]),
                "error": f"{type(exc).__name__}: {exc}",
                "mode": "ACTION_CARD",
                "trace_id": trace_id,
            }
            self.trace_logger.record_tool_call(
                trace_id,
                tool="screen_surface",
                arguments=args,
                result=err,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return err

        self.trace_logger.bind_proposal(proposal_id, trace_id)
        decision_payload = {
            "kind": "ACTION_CARD",
            "title": args["title"],
            "reason": args["reason"],
            "buttons": args["buttons"],
            "action_type": args["action_type"],
            "action_payload": args["action_payload"],
        }
        result = {
            "ok": True,
            "mode": "ACTION_CARD",
            "trace_id": trace_id,
            "proposal_id": proposal_id,
            "buttons": args["buttons"],
            "expires_at": self.state_dict.get("proposal_expires_at", 0.0),
        }
        self.trace_logger.record_decision(trace_id, decision_payload, proposal_id=proposal_id)
        self.trace_logger.record_tool_call(
            trace_id,
            tool="screen_surface",
            arguments=args,
            result=result,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
        return result

    def _invoke_body_feedback(self, raw_args: dict[str, Any]) -> dict[str, Any]:
        args = validate_body_feedback_args(raw_args)
        t0 = time.perf_counter()
        trace_id = args.get("trace_id") or ""
        blocked = self.safety_belt.check_hardware_write(block_in_privacy=False)
        if blocked is not None:
            if trace_id:
                self.trace_logger.record_tool_call(
                    trace_id,
                    tool="body_feedback",
                    arguments=args,
                    result=blocked,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
            return blocked

        servo_res: Optional[dict[str, Any]] = None
        expr_res: Optional[dict[str, Any]] = None
        try:
            has_servo = any(k in args for k in ("servo_angle", "servo_delta_deg", "servo_motion"))
            if has_servo:
                if self._servo_executor is None:
                    raise RuntimeError("servo_executor_not_bound")
                servo_cmd: dict[str, Any] = {"type": "servo", "actor": "dsh_central_brain", "reason": "body_feedback"}
                if "servo_angle" in args:
                    servo_cmd["angle"] = args["servo_angle"]
                elif "servo_delta_deg" in args:
                    servo_cmd["delta_deg"] = args["servo_delta_deg"]
                else:
                    servo_cmd["action"] = args["servo_motion"]
                servo_res = dict(self._servo_executor(servo_cmd) or {"ok": False})
                if not servo_res.get("ok"):
                    raise RuntimeError(str(servo_res.get("error") or "servo_execution_failed"))

            if "expression" in args:
                if self._expression_executor is None:
                    raise RuntimeError("expression_executor_not_bound")
                expr_res = dict(self._expression_executor(args["expression"]) or {"ok": False})
                if not expr_res.get("ok"):
                    raise RuntimeError(str(expr_res.get("error") or "expression_execution_failed"))

            self.safety_belt.record_success()
        except Exception as exc:
            fuse = self.safety_belt.record_failure()
            err = {
                "ok": False,
                "blocked": bool(fuse["circuit_open"]),
                "error": f"{type(exc).__name__}: {exc}",
                "consecutive_failures": fuse["consecutive_failures"],
            }
            if trace_id:
                self.trace_logger.record_tool_call(
                    trace_id,
                    tool="body_feedback",
                    arguments=args,
                    result=err,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
            return err

        result: dict[str, Any] = {"ok": True}
        if servo_res is not None:
            result["servo"] = servo_res
        if expr_res is not None:
            result["expression"] = expr_res
        if trace_id:
            self.trace_logger.record_tool_call(
                trace_id,
                tool="body_feedback",
                arguments=args,
                result=result,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
        return result

    def _invoke_sleep_silent(self, raw_args: dict[str, Any]) -> dict[str, Any]:
        args = validate_sleep_silent_args(raw_args)
        t0 = time.perf_counter()
        trace_id = args["trace_id"]
        decision: dict[str, Any] = {
            "kind": "SILENT",
            "reason": args["reason"],
        }
        if "next_check_hint_s" in args:
            decision["next_check_hint_s"] = args["next_check_hint_s"]
        result = {
            "ok": True,
            "decision": "SILENT",
            "trace_id": trace_id,
            "reason": args["reason"],
        }
        self.trace_logger.record_decision(trace_id, decision)
        self.trace_logger.record_tool_call(
            trace_id,
            tool="sleep_silent",
            arguments=args,
            result=result,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
        return result

    def record_kiosk_feedback(
        self,
        *,
        decision: str,
        proposal_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        actor: str = "touch_7inch",
        button_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Write back user interaction from the 7-inch screen to the originating trace_id."""
        return self.trace_logger.record_user_feedback(
            decision=decision,
            trace_id=trace_id,
            proposal_id=proposal_id,
            actor=actor,
            button_id=button_id,
        )


def _is_loopback_client(addr: str) -> bool:
    return str(addr or "") in ("127.0.0.1", "::1")


class BodyToolsHTTP:
    """Loopback-only HTTP mixin exposing atomic body tools & blackbox traces to on-board dsh."""

    body_tools: Optional[BodyAtomicTools] = None

    def _require_loopback_body_client(self) -> bool:
        if _is_loopback_client(self.client_address[0]):
            return True
        self._send_json({"ok": False, "error": "Loopback access required for body atomic tools"}, 403)
        return False

    def _body_tools_get(self) -> bool:
        svc = self.body_tools
        if svc is None:
            return False
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/body/"):
            return False
        if not self._require_loopback_body_client():
            return True
        if path == "/api/body/tools":
            self._send_json({
                "ok": True,
                "tools": svc.list_tools(),
                "safety_belt": svc.safety_belt.budget_snapshot(),
            })
            return True
        if path == "/api/body/traces":
            qs = parse_qs(parsed.query)
            limit = int((qs.get("limit") or ["30"])[0])
            self._send_json({"ok": True, "traces": svc.trace_logger.list_traces(limit=limit)})
            return True
        if path.startswith("/api/body/traces/"):
            tid = path[len("/api/body/traces/"):].strip("/")
            rec = svc.trace_logger.get_trace(tid)
            if rec is None:
                self._send_json({"ok": False, "error": "trace_not_found"}, 404)
                return True
            self._send_json({"ok": True, "trace": rec})
            return True
        return False

    def _body_tools_post(self) -> bool:
        svc = self.body_tools
        if svc is None:
            return False
        parsed = urlparse(self.path)
        if parsed.path != "/api/body/invoke":
            return False
        if not self._require_loopback_body_client():
            return True
        try:
            body = self._read_json_body(max_bytes=65536)
        except Exception as exc:
            self._send_json({"ok": False, "error": f"invalid_json: {exc}"}, 400)
            return True
        if not isinstance(body, dict):
            self._send_json({"ok": False, "error": "request body must be an object"}, 400)
            return True
        tool = body.get("tool")
        arguments = body.get("arguments")
        try:
            res = svc.invoke(str(tool or ""), {} if arguments is None else arguments)
        except SchemaValidationError as exc:
            self._send_json({"ok": False, "error": f"schema_validation_error: {exc}"}, 400)
            return True
        status = 200
        if not res.get("ok"):
            err = str(res.get("error") or "")
            if err in ("card_cooldown_active", "hourly_card_limit_exceeded"):
                status = 429
            elif err in ("kill_switch_latched", "privacy_shield_active"):
                status = 403
            elif err == "hardware_circuit_open":
                status = 503
            else:
                status = 500
        self._send_json(res, status)
        return True


def build_body_atomic_tools(
    *,
    core: Any,
    state_dict: dict[str, Any],
    calendar: Any,
    agent_hub: Any,
    hub_capabilities: Any,
    director: Any,
    on_screen_changed: Callable[[], None],
    trace_log_path: Optional[str] = None,
    timeline_log_path: Optional[str] = None,
    max_cards_per_hour: Optional[int] = None,
    min_card_cooldown_s: Optional[float] = None,
) -> BodyAtomicTools:
    """Wire BodyAtomicTools + PhysicalSafetyBelt + BlackboxTraceLogger to board hardware services."""
    import datetime
    import os
    from pathlib import Path
    import threading

    cal_dir = getattr(calendar, "directory", None)
    default_trace = (
        Path(cal_dir) / "blackbox_traces.jsonl"
        if cal_dir is not None
        else Path(os.environ.get("AURA_BLACKBOX_LOG", "/opt/aura_x5/data/blackbox_traces.jsonl"))
    )
    resolved_trace = Path(trace_log_path) if trace_log_path else default_trace
    default_timeline = (
        Path(cal_dir) / "timeline_notes.jsonl"
        if cal_dir is not None
        else Path(os.environ.get("AURA_TIMELINE_NOTES_LOG", "/opt/aura_x5/data/timeline_notes.jsonl"))
    )
    resolved_timeline = Path(timeline_log_path) if timeline_log_path else default_timeline
    timeline_lock = threading.Lock()
    resolved_hourly = int(
        max_cards_per_hour
        if max_cards_per_hour is not None
        else os.environ.get("AURA_MAX_CARDS_PER_HOUR", "6")
    )
    resolved_cooldown = float(
        min_card_cooldown_s
        if min_card_cooldown_s is not None
        else os.environ.get("AURA_MIN_CARD_COOLDOWN_S", "120")
    )

    safety = PhysicalSafetyBelt(
        max_cards_per_hour=resolved_hourly,
        min_card_cooldown_s=resolved_cooldown,
        kill_check=lambda: bool(getattr(core, "kill_latched", False)),
        privacy_check=lambda: bool(state_dict.get("privacy_shield")),
    )
    tracer = BlackboxTraceLogger(log_path=resolved_trace)

    def _prune_memory_item(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            return {}
        kept = ("id", "source_type", "title", "anchored_memory", "summary", "created_at")
        return {k: raw[k] for k in kept if k in raw and raw[k] not in (None, "")}

    def _read_context(query: str, limit: int, include_memories: bool) -> dict[str, Any]:
        priv = bool(state_dict.get("privacy_shield"))
        try:
            cal = calendar.status(private=priv)
        except TypeError:
            cal = dict(calendar.status())
        today_iso = datetime.datetime.now(_local_tz()).date().isoformat()
        today_events = [e for e in (cal.get("events") or []) if e.get("date") == today_iso][:8]
        raw_memories = agent_hub.search_memories(query=query, limit=limit) if (include_memories and not priv) else []
        memories = [_prune_memory_item(m) for m in raw_memories if isinstance(m, dict)]
        return {
            "calendar": {
                "online": bool(cal.get("online")),
                "stale": bool(cal.get("stale")) if cal.get("online") else False,
                "today_events": today_events,
            },
            "memories": memories,
        }

    def _exec_servo(cmd: dict[str, Any]) -> dict[str, Any]:
        return hub_capabilities.invoke("cap.board.servo", cmd, source="body_atomic_tools")

    def _exec_expression(expr: str) -> dict[str, Any]:
        snap = director.set_state(expr, reason="body_feedback", choreograph=False)
        return {"ok": True, "state": snap.get("state", expr)}

    def _write_note(title: str, note: str, source: str) -> dict[str, Any]:
        note_id = f"note-{int(time.time())}-{secrets.token_hex(4)}"
        entry = {
            "note_id": note_id,
            "timestamp": tracer._clock_iso(),
            "title": title,
            "note": note,
            "source": source,
        }
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        with timeline_lock:
            resolved_timeline.parent.mkdir(parents=True, exist_ok=True)
            with resolved_timeline.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
        return {
            "ok": True,
            "note_id": note_id,
            "path": str(resolved_timeline),
            "title": title,
            "note": note,
            "source": source,
        }

    return BodyAtomicTools(
        core=core,
        state_dict=state_dict,
        safety_belt=safety,
        trace_logger=tracer,
        context_reader=_read_context,
        servo_executor=_exec_servo,
        expression_executor=_exec_expression,
        timeline_note_writer=_write_note,
        on_screen_changed=on_screen_changed,
    )


DEFAULT_DSH_WAKE_URL = "http://127.0.0.1:3081/wake"


def _resolve_loopback_wake_url(wake_url: Optional[str] = None) -> str:
    raw = str(wake_url or os.environ.get("AURA_DSH_WAKE_URL") or DEFAULT_DSH_WAKE_URL).strip()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"dsh wake URL must target loopback HTTP, got: {raw}")
    return raw


def send_dsh_wake_sync(
    signal_type: str,
    *,
    source: str,
    payload: Optional[dict[str, Any]] = None,
    trace_id: Optional[str] = None,
    wait: bool = False,
    wake_url: Optional[str] = None,
    timeout_s: float = 1.5,
) -> dict[str, Any]:
    """Send an objective signal to the board-resident `dsh` loopback /wake endpoint."""
    try:
        url = _resolve_loopback_wake_url(wake_url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    body: dict[str, Any] = {
        "signal_type": str(signal_type or "board_signal"),
        "source": str(source or "board"),
        "payload": dict(payload or {}),
        "wait": bool(wait),
    }
    if trace_id:
        body["trace_id"] = str(trace_id)
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace").strip()
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed.get("error"):
                    detail = str(parsed["error"])
                else:
                    detail = raw[:240]
        except Exception:
            pass
        msg = f"HTTP {exc.code}: {detail}" if detail else f"{type(exc).__name__}: {exc}"
        return {"ok": False, "status": exc.code, "error": msg}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


NOISY_WAKE_EVENT_TOPICS = frozenset({
    "voice.energy",
    "voice.state",
    "voice.ready",
    "voice.volume",
    "voice.mute",
    "voice.profile",
    "voice.speech_start",
    "voice.utterance",
    "voice.reply",
    "voice.stop",
    "voice.barge_in",
    "voice.transcript",
    "gesture.position",
    "gesture.ready",
    "gesture.heartbeat",
})


def should_wake_dsh_for_event(
    event: Optional[dict[str, Any]],
    director_result: Optional[dict[str, Any]] = None,
) -> bool:
    """Filter high-frequency telemetry streams and routine service heartbeats from waking dsh."""
    if isinstance(director_result, dict) and director_result.get("lightweight"):
        return False
    if not isinstance(event, dict):
        return False
    topic = str(event.get("topic") or "").strip().lower()
    if topic in NOISY_WAKE_EVENT_TOPICS:
        return False
    if event.get("heartbeat") is True:
        return False
    if topic == "input.gesture" and str(event.get("kind") or "").strip().lower() == "position":
        return False
    return True


def _report_dsh_wake_failure(signal_type: str, source: str, res: dict[str, Any]) -> None:
    err = str(res.get("error") or "unknown_wake_error")
    print(f"[aura-dsh-wake] failed signal={signal_type} source={source}: {err}", file=sys.stderr, flush=True)
    try:
        if __package__:
            from .agent_telemetry import SHARED_EVENT_STREAM
        else:
            from agent_telemetry import SHARED_EVENT_STREAM
        SHARED_EVENT_STREAM.emit(
            "resident_dsh",
            "wake_error",
            f"唤醒板端常驻 dsh 失败 [{signal_type}]: {err[:140]}",
            status="error",
            detail={"signal_type": signal_type, "source": source, "error": err},
        )
    except Exception:
        pass


def notify_dsh_wake(
    signal_type: str,
    *,
    source: str,
    payload: Optional[dict[str, Any]] = None,
    trace_id: Optional[str] = None,
    wake_url: Optional[str] = None,
    timeout_s: float = 1.5,
) -> threading.Thread:
    """Non-blocking wake signal with loud stderr + SHARED_EVENT_STREAM error reporting on failure."""
    def _runner() -> None:
        res = send_dsh_wake_sync(
            signal_type,
            source=source,
            payload=payload,
            trace_id=trace_id,
            wait=False,
            wake_url=wake_url,
            timeout_s=timeout_s,
        )
        if not isinstance(res, dict) or not res.get("ok"):
            _report_dsh_wake_failure(signal_type, source, res if isinstance(res, dict) else {"error": str(res)})

    thread = threading.Thread(target=_runner, name="aura-dsh-wake", daemon=True)
    thread.start()
    return thread


def forward_director_signal(
    signal: Optional[dict[str, Any]],
    *,
    source: str,
    wake_url: Optional[str] = None,
) -> bool:
    """Forward objective sensor signals emitted by CharacterDirector.observe_vision / tick to resident dsh."""
    if not isinstance(signal, dict) or signal.get("type") != "sensor_signal":
        return False
    sig_name = str(signal.get("signal") or "").strip()
    if not sig_name:
        return False
    facts = signal.get("facts") if isinstance(signal.get("facts"), dict) else {}
    notify_dsh_wake(sig_name, source=source, payload=facts, wake_url=wake_url)
    return True


def probe_resident_dsh_health(wake_url: Optional[str] = None, timeout_s: float = 0.4) -> bool:
    """Check whether the board-resident `dsh` loopback wake server is reachable."""
    try:
        url = _resolve_loopback_wake_url(wake_url)
        parsed = urlparse(url)
        health_url = f"http://{parsed.netloc}/health"
        with urllib.request.urlopen(health_url, timeout=float(timeout_s)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(isinstance(data, dict) and data.get("ok") and data.get("resident"))
    except Exception:
        return False


