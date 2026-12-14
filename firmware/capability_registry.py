"""Unified Board-Side Capability Registry, Permission Gate & Audit Log.

Mirrors `packages/aura-capability-core` and `contracts/aura-contract.json` on RDK X5 so
every hardware action, voice/gesture hub command, and board-executed proposal flows
through one registration, kill-switch/privacy gate, and audit trail.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable


RISK_LEVELS = ("read", "write_local", "external", "hardware_control")
CATEGORIES = ("hardware", "desktop", "calendar", "knowledge", "chat", "cloud")


@dataclass(frozen=True)
class CapabilityDescriptor:
    id: str
    name: str
    category: str
    risk_level: str
    description: str
    handler: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    requires_approval: bool = False
    blocked_in_privacy: bool = False
    blocked_by_kill: bool = True

    def meta(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "risk_level": self.risk_level,
            "description": self.description,
            "requires_approval": self.requires_approval,
            "blocked_in_privacy": self.blocked_in_privacy,
            "blocked_by_kill": self.blocked_by_kill,
        }


class BoardCapabilityRegistry:
    """Thread-safe capability registry enforcing kill-switch, privacy, approval, and auditing."""

    def __init__(
        self,
        *,
        kill_check: Callable[[], bool] = lambda: False,
        privacy_check: Callable[[], bool] = lambda: False,
        max_audit: int = 128,
    ) -> None:
        self._kill_check = kill_check
        self._privacy_check = privacy_check
        self._max_audit = max_audit
        self._lock = threading.RLock()
        self._caps: dict[str, CapabilityDescriptor] = {}
        self._audit: list[dict[str, Any]] = []

    def register(self, descriptor: CapabilityDescriptor) -> CapabilityDescriptor:
        if descriptor.category not in CATEGORIES:
            raise ValueError(f"invalid category: {descriptor.category}")
        if descriptor.risk_level not in RISK_LEVELS:
            raise ValueError(f"invalid risk_level: {descriptor.risk_level}")
        if not descriptor.id or not callable(descriptor.handler):
            raise ValueError("capability requires id and callable handler")
        with self._lock:
            self._caps[descriptor.id] = descriptor
        return descriptor

    def list_capabilities(self) -> list[dict[str, Any]]:
        with self._lock:
            return [cap.meta() for cap in self._caps.values()]

    def recent_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit[-max(1, limit):])

    def _record(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self._audit.append(entry)
            if len(self._audit) > self._max_audit:
                self._audit = self._audit[-self._max_audit:]

    def invoke(
        self,
        capability_id: str,
        args: dict[str, Any] | None = None,
        *,
        source: str = "board",
        approved_by: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cap = self._caps.get(capability_id)
        if cap is None:
            self._record({
                "ts": time.time(),
                "capability_id": capability_id,
                "ok": False,
                "blocked": True,
                "reason": "unregistered_capability",
                "source": source,
            })
            return {"ok": False, "error": f"unsupported_action:{capability_id}"}

        if cap.blocked_by_kill and self._kill_check():
            self._record({
                "ts": time.time(),
                "capability_id": capability_id,
                "ok": False,
                "blocked": True,
                "reason": "kill_switch_latched",
                "source": source,
            })
            return {"ok": False, "blocked": True, "error": "kill_switch_latched"}

        if cap.blocked_in_privacy and self._privacy_check():
            self._record({
                "ts": time.time(),
                "capability_id": capability_id,
                "ok": False,
                "blocked": True,
                "reason": "privacy_shield_active",
                "source": source,
            })
            return {"ok": False, "blocked": True, "error": "privacy_shield_active"}

        if cap.requires_approval and not approved_by:
            self._record({
                "ts": time.time(),
                "capability_id": capability_id,
                "ok": False,
                "blocked": True,
                "reason": "approval_required",
                "source": source,
            })
            return {"ok": False, "blocked": True, "error": "approval_required"}

        t0 = time.monotonic()
        context = {"source": source, "approved_by": approved_by}
        try:
            result = cap.handler(args or {}, context)
        except Exception as exc:
            self._record({
                "ts": time.time(),
                "capability_id": capability_id,
                "ok": False,
                "blocked": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "source": source,
                "approved_by": approved_by,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            })
            raise

        self._record({
            "ts": time.time(),
            "capability_id": capability_id,
            "ok": bool(result.get("ok", True)),
            "blocked": False,
            "reason": "allowed",
            "source": source,
            "approved_by": approved_by,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        })
        return result
