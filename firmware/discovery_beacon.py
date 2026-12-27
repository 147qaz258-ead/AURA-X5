"""AURA-X5 LAN UDP Discovery Beacon & 6-Digit Dynamic Pairing Session Manager.

Keeps hdmi_server.py lean while giving desktop/browser clients:
  1. Sub-second LAN auto-discovery via UDP port 18089 (no hardcoded IPs).
  2. Human-friendly 6-digit temporary pairing code (5 min TTL, max 5 attempts,
     constant-time comparison, private-LAN only) that provisions the same
     32-byte AES-256-GCM key used by CalendarSync / ProposalService.
"""
from __future__ import annotations

import hmac
import json
import secrets
import socket
import threading
import time
from typing import Any, Callable, Optional

DISCOVERY_UDP_PORT = 18089
DISCOVERY_MAGIC = b"AURA_DISCOVER_V1"


def detect_lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class PairingCodeManager:
    """Issues short-lived 6-digit pairing codes for local-network pairing."""

    def __init__(
        self,
        calendar_sync: Any,
        *,
        on_code_issued: Optional[Callable[[str, int], None]] = None,
        on_paired: Optional[Callable[[], None]] = None,
        ttl_seconds: int = 300,
    ) -> None:
        self.calendar = calendar_sync
        self.on_code_issued = on_code_issued
        self.on_paired = on_paired
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._code: Optional[str] = None
        self._expires_at: float = 0.0
        self._attempts: int = 0

    def _ensure_board_key_hex(self) -> str:
        """Ensure calendar.key exists on the board and reload CalendarSync cipher."""
        key_path = self.calendar.directory / "calendar.key"
        self.calendar.directory.mkdir(parents=True, exist_ok=True)
        existing_hex = ""
        if key_path.is_file():
            raw = key_path.read_text(encoding="utf-8", errors="ignore").strip()
            if len(raw) == 64:
                try:
                    bytes.fromhex(raw)
                    existing_hex = raw.lower()
                except ValueError:
                    existing_hex = ""
        if not existing_hex:
            existing_hex = secrets.token_hex(32)
            tmp = key_path.with_suffix(".key.tmp")
            tmp.write_text(existing_hex + "\n", encoding="utf-8")
            tmp.replace(key_path)
            # Hot-load cipher into live CalendarSync instance if it was previously unconfigured
            if getattr(self.calendar, "cipher", None) is None:
                try:
                    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

                    self.calendar.cipher = AESGCM(bytes.fromhex(existing_hex))
                except Exception:
                    pass
        return existing_hex

    def request_code(self) -> dict[str, Any]:
        with self._lock:
            code = f"{secrets.randbelow(1_000_000):06d}"
            self._code = code
            self._expires_at = time.time() + self.ttl_seconds
            self._attempts = 0
        if self.on_code_issued is not None:
            try:
                self.on_code_issued(code, self.ttl_seconds)
            except Exception:
                pass
        return {
            "ok": True,
            "expires_in": self.ttl_seconds,
            "code_hint": f"{code[:2]}****",
            "message": "6 位动态配对码已显示在 AURA-X5 屏幕上，请在 5 分钟内输入。",
        }

    def claim_code(self, raw_code: str) -> dict[str, Any]:
        cleaned = "".join(ch for ch in str(raw_code or "") if ch.isdigit())
        with self._lock:
            now = time.time()
            if not self._code or now > self._expires_at:
                self._code = None
                return {"ok": False, "error": "配对码已过期，请重新点击获取 6 位配对码"}
            if self._attempts >= 5:
                self._code = None
                return {"ok": False, "error": "错误次数过多，配对码已失效，请重新获取"}
            self._attempts += 1
            if len(cleaned) != 6 or not hmac.compare_digest(cleaned, self._code):
                remaining = max(0, 5 - self._attempts)
                return {"ok": False, "error": f"配对码不正确（还可重试 {remaining} 次）"}
            # Consume code on success
            self._code = None
            self._expires_at = 0.0
            key_hex = self._ensure_board_key_hex()

        if self.on_paired is not None:
            try:
                self.on_paired()
            except Exception:
                pass
        return {
            "ok": True,
            "key": key_hex,
            "message": "配对码验证通过，端到端加密通道已建立。",
        }


def start_discovery_beacon(
    *,
    http_port: int = 18080,
    state_dict: Optional[dict[str, Any]] = None,
    calendar_sync: Any = None,
    udp_port: int = DISCOVERY_UDP_PORT,
) -> Optional[threading.Thread]:
    """Start a lightweight background UDP responder for LAN auto-discovery."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        sock.bind(("0.0.0.0", udp_port))
        sock.settimeout(1.0)
    except OSError:
        return None

    def _serve() -> None:
        while True:
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            if DISCOVERY_MAGIC not in data:
                continue
            lan_ip = detect_lan_ip()
            st = state_dict or {}
            payload = {
                "aura_x5": True,
                "endpoint": f"http://{lan_ip}:{http_port}",
                "host": lan_ip,
                "port": http_port,
                "label": f"AURA-X5 ({lan_ip})",
                "bpu_model": st.get("bpu_model"),
                "soc_temp_c": st.get("soc_temp_c"),
                "pairing_ready": bool(getattr(calendar_sync, "cipher", None) is not None),
            }
            try:
                sock.sendto(json.dumps(payload, ensure_ascii=False).encode("utf-8"), addr)
            except OSError:
                pass

    thread = threading.Thread(target=_serve, name="aura-udp-discovery", daemon=True)
    thread.start()
    return thread
