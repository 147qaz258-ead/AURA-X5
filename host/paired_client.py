"""Authenticated AES-256-GCM client for talking to paired RDK X5 endpoints.

Used by Python host helpers (`pc_live_agent.py`, `dsh_worker.py`) in place of
legacy plaintext WebSocket writes. Reads `calendar-pairing.json` configured by
the desktop console or via `AURA_PAIRING_FILE`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import time
from typing import Any, Optional
import urllib.request

BRIDGE_REQUEST_AAD = b"aura-bridge-request/1"
BRIDGE_REPLY_AAD = b"aura-bridge-reply/1"
PROPOSAL_REQUEST_AAD = b"aura-proposal-request/1"
PROPOSAL_REPLY_AAD = b"aura-proposal-reply/1"


def discover_pairing_file() -> Optional[Path]:
    explicit = os.environ.get("AURA_PAIRING_FILE", "").strip()
    if explicit:
        p = Path(explicit)
        return p if p.is_file() else None
    candidates = []
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        candidates.extend([
            Path(appdata) / "com.personaltimeline.wallpaper" / "calendar-pairing.json",
            Path(appdata) / "Personal Timeline" / "calendar-pairing.json",
            Path(appdata) / "aura-desktop-console" / "calendar-pairing.json",
        ])
    data_dir = os.environ.get("PERSONAL_TIMELINE_DATA_DIR", "").strip()
    if data_dir:
        candidates.insert(0, Path(data_dir) / "calendar-pairing.json")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


class PairedBoardClient:
    """Encrypted request/reply client for paired RDK X5 `/api/bridge` and `/api/proactive`."""

    def __init__(self, endpoint: str, key_hex: str, timeout: float = 4.0) -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key = bytes.fromhex(key_hex.strip())
        if len(key) != 32:
            raise ValueError("expected 32-byte hex pairing key")
        self.endpoint = endpoint.rstrip("/")
        self.cipher = AESGCM(key)
        self.timeout = timeout

    @classmethod
    def from_pairing_file(cls, path: Optional[Path] = None, timeout: float = 4.0) -> "PairedBoardClient":
        target = Path(path) if path else discover_pairing_file()
        if target is None or not target.is_file():
            raise FileNotFoundError(
                "未找到配对文件 calendar-pairing.json（请先通过桌面客户端配对 RDK X5 或设置 AURA_PAIRING_FILE）"
            )
        raw = json.loads(target.read_text(encoding="utf-8"))
        return cls(str(raw["endpoint"]), str(raw["key"]), timeout=timeout)

    def _get_challenge(self) -> str:
        req = urllib.request.Request(f"{self.endpoint}/api/timeline?challenge=1", method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            challenge = resp.read().decode("ascii").strip()
        if len(challenge) != 32:
            raise ValueError("invalid board challenge")
        return challenge

    def _encrypted_post(
        self,
        path: str,
        body_obj: dict[str, Any],
        req_aad: bytes,
        reply_aad: bytes,
    ) -> dict[str, Any]:
        nonce = secrets.token_bytes(12)
        plaintext = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
        envelope = nonce + self.cipher.encrypt(nonce, plaintext, req_aad)
        req = urllib.request.Request(
            f"{self.endpoint}{path}",
            data=envelope,
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw_reply = resp.read()
        decrypted = self.cipher.decrypt(raw_reply[:12], raw_reply[12:], reply_aad)
        if decrypted[:12] != nonce:
            raise ValueError("mismatched encrypted reply nonce")
        return json.loads(decrypted[12:].decode("utf-8"))

    def send_bridge(self, op: str, payload: dict[str, Any]) -> dict[str, Any]:
        challenge = self._get_challenge()
        return self._encrypted_post(
            "/api/bridge",
            {
                "challenge": challenge,
                "sent_at": int(time.time() * 1000),
                "op": op,
                "payload": payload,
            },
            BRIDGE_REQUEST_AAD,
            BRIDGE_REPLY_AAD,
        )

    def send_proposal(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        challenge = self._get_challenge()
        return self._encrypted_post(
            "/api/proactive",
            {
                "challenge": challenge,
                "sent_at": int(time.time() * 1000),
                "op": op,
                "args": args,
            },
            PROPOSAL_REQUEST_AAD,
            PROPOSAL_REPLY_AAD,
        )

    def wait_for_decision(self, proposal_id: str, timeout_s: float = 30.0, interval_s: float = 0.6) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            res = self.send_bridge("poll_decision", {"proposal_id": proposal_id})
            if not res.get("ok"):
                return res
            if res.get("decision") in ("approve", "reject"):
                return res
            time.sleep(interval_s)
        return {"ok": True, "proposal_id": proposal_id, "approved": False, "decision": "timeout"}
