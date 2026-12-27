"""Physical Safety Belt & Finite Output Protocol Validator for AURA-X5.

Strictly enforces hardware-level guardrails without semantic judgement:
  1. Finite output protocol: SILENT | TIMELINE_NOTE | ACTION_CARD.
  2. Strict schema validation (fail-fast on missing/unknown/out-of-range fields).
  3. Rolling 1-hour hard cap on proactive ACTION_CARD presentations.
  4. Minimum cooldown interval between proactive ACTION_CARD presentations.
  5. Kill-switch, privacy shield, and consecutive-exception circuit breaker.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional

OUTPUT_PROTOCOL_MODES = ("SILENT", "TIMELINE_NOTE", "ACTION_CARD")
SCREEN_SURFACE_MODES = ("ACTION_CARD", "TIMELINE_NOTE", "STANDBY")
MICRO_DECISION_INTENTS = ("accept", "snooze", "dismiss")
ALLOWED_SERVO_MOTIONS = ("center", "nod", "left", "right", "glance_left", "glance_right", "scan")
ALLOWED_EXPRESSIONS = ("IDLE", "LISTENING", "THINKING", "SPEAKING", "HAPPY", "SURPRISED", "SLEEPING")


def _load_contract_action_types() -> tuple[str, ...]:
    """Load canonical action types from single-source contracts/aura-contract.json."""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    env_path = os.environ.get("AURA_CONTRACT_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend([
        here.parents[2] / "contracts" / "aura-contract.json",
        here.parents[1] / "contracts" / "aura-contract.json",
    ])
    for path in candidates:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            actions = data.get("actions")
            if not isinstance(actions, dict) or not actions:
                raise ValueError(f"invalid actions map in contract: {path}")
            return tuple(str(k) for k in actions.keys())
    raise FileNotFoundError(
        "contracts/aura-contract.json not found; set AURA_CONTRACT_PATH to the single-source contract"
    )


ALLOWED_CARD_ACTION_TYPES: tuple[str, ...] = _load_contract_action_types()

SERVO_MIN_DEG = 30.0
SERVO_MAX_DEG = 150.0
SERVO_MAX_DELTA_DEG = 60.0
MAX_ACTION_CARD_BUTTONS = 3


class SchemaValidationError(ValueError):
    """Raised immediately when tool inputs or output protocol payloads violate strict schema."""


def _reject_unknown_keys(data: dict[str, Any], allowed: set[str], *, context: str) -> None:
    extra = sorted(set(data.keys()) - allowed)
    if extra:
        raise SchemaValidationError(f"{context}: unexpected field(s): {', '.join(extra)}")


def _require_nonempty_str(
    data: dict[str, Any],
    key: str,
    *,
    max_len: int,
    context: str,
) -> str:
    val = data.get(key)
    if not isinstance(val, str):
        raise SchemaValidationError(f"{context}.{key} must be a string")
    cleaned = val.strip()
    if not cleaned:
        raise SchemaValidationError(f"{context}.{key} must be non-empty")
    if len(cleaned) > max_len:
        raise SchemaValidationError(f"{context}.{key} exceeds max length {max_len}")
    return cleaned


def _optional_str(
    data: dict[str, Any],
    key: str,
    *,
    max_len: int,
    context: str,
    default: str = "",
) -> str:
    if key not in data or data[key] is None:
        return default
    val = data[key]
    if not isinstance(val, str):
        raise SchemaValidationError(f"{context}.{key} must be a string")
    cleaned = val.strip()
    if len(cleaned) > max_len:
        raise SchemaValidationError(f"{context}.{key} exceeds max length {max_len}")
    return cleaned


def _require_finite_number(
    val: Any,
    *,
    min_val: float,
    max_val: float,
    field: str,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise SchemaValidationError(f"{field} must be a number")
    num = float(val)
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise SchemaValidationError(f"{field} must be within [{min_val}, {max_val}]")
    return num


def validate_read_context_args(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise SchemaValidationError("read_body_context args must be an object")
    _reject_unknown_keys(
        args,
        {"include_memories", "memory_query", "memory_limit", "trace_id"},
        context="read_body_context",
    )
    include_memories = args.get("include_memories", True)
    if not isinstance(include_memories, bool):
        raise SchemaValidationError("read_body_context.include_memories must be a boolean")
    memory_query = _optional_str(args, "memory_query", max_len=80, context="read_body_context")
    raw_limit = args.get("memory_limit", 5)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or not (1 <= raw_limit <= 10):
        raise SchemaValidationError("read_body_context.memory_limit must be an integer in [1, 10]")
    trace_id = _optional_str(args, "trace_id", max_len=64, context="read_body_context")
    return {
        "include_memories": include_memories,
        "memory_query": memory_query,
        "memory_limit": raw_limit,
        "trace_id": trace_id,
    }


def validate_action_card_buttons(raw_buttons: Any) -> list[dict[str, str]]:
    if not isinstance(raw_buttons, list):
        raise SchemaValidationError("ACTION_CARD.buttons must be an array")
    if not (1 <= len(raw_buttons) <= MAX_ACTION_CARD_BUTTONS):
        raise SchemaValidationError(
            f"ACTION_CARD.buttons must contain 1 to {MAX_ACTION_CARD_BUTTONS} micro-decision buttons"
        )
    validated: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_buttons):
        ctx = f"ACTION_CARD.buttons[{idx}]"
        if not isinstance(item, dict):
            raise SchemaValidationError(f"{ctx} must be an object")
        _reject_unknown_keys(item, {"id", "label", "intent"}, context=ctx)
        btn_id = _require_nonempty_str(item, "id", max_len=24, context=ctx)
        label = _require_nonempty_str(item, "label", max_len=16, context=ctx)
        intent = _require_nonempty_str(item, "intent", max_len=16, context=ctx)
        if intent not in MICRO_DECISION_INTENTS:
            raise SchemaValidationError(
                f"{ctx}.intent must be one of {', '.join(MICRO_DECISION_INTENTS)}"
            )
        if btn_id in seen_ids:
            raise SchemaValidationError(f"{ctx}.id duplicate: {btn_id}")
        seen_ids.add(btn_id)
        validated.append({"id": btn_id, "label": label, "intent": intent})
    return validated


def validate_screen_surface_args(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise SchemaValidationError("screen_surface args must be an object")
    mode = _require_nonempty_str(args, "mode", max_len=24, context="screen_surface")
    if mode not in SCREEN_SURFACE_MODES:
        raise SchemaValidationError(
            f"screen_surface.mode must be one of {', '.join(SCREEN_SURFACE_MODES)}"
        )

    if mode == "ACTION_CARD":
        _reject_unknown_keys(
            args,
            {"mode", "trace_id", "title", "reason", "buttons", "action_type", "action_payload", "ttl_s"},
            context="screen_surface(ACTION_CARD)",
        )
        trace_id = _require_nonempty_str(args, "trace_id", max_len=64, context="screen_surface")
        title = _require_nonempty_str(args, "title", max_len=48, context="ACTION_CARD")
        reason = _require_nonempty_str(args, "reason", max_len=140, context="ACTION_CARD")
        buttons = validate_action_card_buttons(args.get("buttons"))
        action_type = _optional_str(
            args, "action_type", max_len=32, context="ACTION_CARD", default="notify_only"
        )
        if action_type not in ALLOWED_CARD_ACTION_TYPES:
            raise SchemaValidationError(
                f"ACTION_CARD.action_type must be one of {', '.join(ALLOWED_CARD_ACTION_TYPES)}"
            )
        raw_payload = args.get("action_payload", {})
        if not isinstance(raw_payload, dict):
            raise SchemaValidationError("ACTION_CARD.action_payload must be an object")
        ttl_s = _require_finite_number(
            args.get("ttl_s", 25.0), min_val=5.0, max_val=120.0, field="ACTION_CARD.ttl_s"
        )
        return {
            "mode": "ACTION_CARD",
            "trace_id": trace_id,
            "title": title,
            "reason": reason,
            "buttons": buttons,
            "action_type": action_type,
            "action_payload": dict(raw_payload),
            "ttl_s": ttl_s,
        }

    if mode == "TIMELINE_NOTE":
        _reject_unknown_keys(
            args,
            {"mode", "trace_id", "title", "note", "source"},
            context="screen_surface(TIMELINE_NOTE)",
        )
        trace_id = _require_nonempty_str(args, "trace_id", max_len=64, context="screen_surface")
        title = _require_nonempty_str(args, "title", max_len=48, context="TIMELINE_NOTE")
        note = _require_nonempty_str(args, "note", max_len=240, context="TIMELINE_NOTE")
        source = _optional_str(
            args, "source", max_len=32, context="TIMELINE_NOTE", default="central_brain"
        )
        return {
            "mode": "TIMELINE_NOTE",
            "trace_id": trace_id,
            "title": title,
            "note": note,
            "source": source,
        }

    # mode == "STANDBY"
    _reject_unknown_keys(args, {"mode", "trace_id", "reason"}, context="screen_surface(STANDBY)")
    trace_id = _optional_str(args, "trace_id", max_len=64, context="screen_surface")
    reason = _optional_str(args, "reason", max_len=64, context="screen_surface(STANDBY)")
    return {"mode": "STANDBY", "trace_id": trace_id, "reason": reason}


def validate_body_feedback_args(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise SchemaValidationError("body_feedback args must be an object")
    _reject_unknown_keys(
        args,
        {"trace_id", "servo_angle", "servo_delta_deg", "servo_motion", "expression"},
        context="body_feedback",
    )
    trace_id = _optional_str(args, "trace_id", max_len=64, context="body_feedback")

    servo_keys = [k for k in ("servo_angle", "servo_delta_deg", "servo_motion") if args.get(k) is not None]
    if len(servo_keys) > 1:
        raise SchemaValidationError(
            "body_feedback accepts at most one of servo_angle, servo_delta_deg, servo_motion"
        )

    out: dict[str, Any] = {"trace_id": trace_id}
    if args.get("servo_angle") is not None:
        out["servo_angle"] = _require_finite_number(
            args["servo_angle"], min_val=SERVO_MIN_DEG, max_val=SERVO_MAX_DEG, field="body_feedback.servo_angle"
        )
    if args.get("servo_delta_deg") is not None:
        out["servo_delta_deg"] = _require_finite_number(
            args["servo_delta_deg"],
            min_val=-SERVO_MAX_DELTA_DEG,
            max_val=SERVO_MAX_DELTA_DEG,
            field="body_feedback.servo_delta_deg",
        )
    if args.get("servo_motion") is not None:
        motion = _require_nonempty_str(args, "servo_motion", max_len=24, context="body_feedback")
        if motion not in ALLOWED_SERVO_MOTIONS:
            raise SchemaValidationError(
                f"body_feedback.servo_motion must be one of {', '.join(ALLOWED_SERVO_MOTIONS)}"
            )
        out["servo_motion"] = motion

    if args.get("expression") is not None:
        expr = _require_nonempty_str(args, "expression", max_len=24, context="body_feedback")
        if expr not in ALLOWED_EXPRESSIONS:
            raise SchemaValidationError(
                f"body_feedback.expression must be one of {', '.join(ALLOWED_EXPRESSIONS)}"
            )
        out["expression"] = expr

    if len(out) == 1:
        raise SchemaValidationError(
            "body_feedback requires at least one of servo_angle, servo_delta_deg, servo_motion, expression"
        )
    return out


def validate_sleep_silent_args(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise SchemaValidationError("sleep_silent args must be an object")
    _reject_unknown_keys(args, {"trace_id", "reason", "next_check_hint_s"}, context="sleep_silent")
    trace_id = _require_nonempty_str(args, "trace_id", max_len=64, context="sleep_silent")
    reason = _require_nonempty_str(args, "reason", max_len=120, context="sleep_silent")
    out: dict[str, Any] = {"trace_id": trace_id, "reason": reason}
    if args.get("next_check_hint_s") is not None:
        out["next_check_hint_s"] = _require_finite_number(
            args["next_check_hint_s"], min_val=5.0, max_val=3600.0, field="sleep_silent.next_check_hint_s"
        )
    return out


class PhysicalSafetyBelt:
    """Rate limiter, kill/privacy gate, and exception circuit breaker for body hardware tools."""

    def __init__(
        self,
        *,
        max_cards_per_hour: int = 6,
        min_card_cooldown_s: float = 120.0,
        failure_threshold: int = 3,
        circuit_open_s: float = 30.0,
        kill_check: Callable[[], bool] = lambda: False,
        privacy_check: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_cards_per_hour < 1:
            raise ValueError("max_cards_per_hour must be >= 1")
        if min_card_cooldown_s < 0:
            raise ValueError("min_card_cooldown_s must be >= 0")
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if circuit_open_s <= 0:
            raise ValueError("circuit_open_s must be > 0")

        self.max_cards_per_hour = int(max_cards_per_hour)
        self.min_card_cooldown_s = float(min_card_cooldown_s)
        self.failure_threshold = int(failure_threshold)
        self.circuit_open_s = float(circuit_open_s)
        self._kill_check = kill_check
        self._privacy_check = privacy_check
        self._clock = clock
        self._lock = threading.RLock()
        self._card_timestamps: list[float] = []
        self._consecutive_failures: int = 0
        self._circuit_open_until: float = 0.0

    def _prune_window_locked(self, now: float) -> None:
        cutoff = now - 3600.0
        self._card_timestamps = [ts for ts in self._card_timestamps if ts > cutoff]

    def check_circuit(self) -> Optional[dict[str, Any]]:
        now = float(self._clock())
        with self._lock:
            if now < self._circuit_open_until:
                return {
                    "ok": False,
                    "blocked": True,
                    "error": "hardware_circuit_open",
                    "retry_after_s": round(self._circuit_open_until - now, 2),
                }
        return None

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._circuit_open_until = 0.0

    def record_failure(self) -> dict[str, Any]:
        now = float(self._clock())
        with self._lock:
            self._consecutive_failures += 1
            opened = False
            if self._consecutive_failures >= self.failure_threshold:
                self._circuit_open_until = now + self.circuit_open_s
                opened = True
            return {
                "consecutive_failures": self._consecutive_failures,
                "circuit_open": opened or now < self._circuit_open_until,
                "retry_after_s": round(max(0.0, self._circuit_open_until - now), 2),
            }

    def reset_circuit(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._circuit_open_until = 0.0

    def check_hardware_write(self, *, block_in_privacy: bool = False) -> Optional[dict[str, Any]]:
        if self._kill_check():
            return {"ok": False, "blocked": True, "error": "kill_switch_latched"}
        if block_in_privacy and self._privacy_check():
            return {"ok": False, "blocked": True, "error": "privacy_shield_active"}
        return self.check_circuit()

    def try_acquire_card_slot(self) -> Optional[dict[str, Any]]:
        """Atomically check and consume one ACTION_CARD presentation slot.

        Returns None when allowed, or a structured block payload when denied.
        """
        gate = self.check_hardware_write(block_in_privacy=True)
        if gate is not None:
            return gate

        now = float(self._clock())
        with self._lock:
            self._prune_window_locked(now)
            if self._card_timestamps:
                elapsed = now - self._card_timestamps[-1]
                if elapsed < self.min_card_cooldown_s:
                    return {
                        "ok": False,
                        "blocked": True,
                        "error": "card_cooldown_active",
                        "retry_after_s": round(self.min_card_cooldown_s - elapsed, 2),
                        "min_cooldown_s": self.min_card_cooldown_s,
                    }
            if len(self._card_timestamps) >= self.max_cards_per_hour:
                oldest = self._card_timestamps[0]
                retry_after = max(0.0, (oldest + 3600.0) - now)
                return {
                    "ok": False,
                    "blocked": True,
                    "error": "hourly_card_limit_exceeded",
                    "retry_after_s": round(retry_after, 2),
                    "hourly_used": len(self._card_timestamps),
                    "hourly_limit": self.max_cards_per_hour,
                }
            self._card_timestamps.append(now)
            return None

    def budget_snapshot(self) -> dict[str, Any]:
        now = float(self._clock())
        with self._lock:
            self._prune_window_locked(now)
            cooldown_rem = 0.0
            if self._card_timestamps:
                cooldown_rem = max(0.0, self.min_card_cooldown_s - (now - self._card_timestamps[-1]))
            return {
                "hourly_used": len(self._card_timestamps),
                "hourly_limit": self.max_cards_per_hour,
                "cooldown_remaining_s": round(cooldown_rem, 2),
                "min_cooldown_s": self.min_card_cooldown_s,
                "circuit_open": now < self._circuit_open_until,
                "consecutive_failures": self._consecutive_failures,
            }
