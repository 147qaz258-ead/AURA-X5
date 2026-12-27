"""Paired Personal Timeline snapshots and the local kiosk calendar."""
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time

SNAPSHOT_AAD = b"aura-calendar-snapshot/1"
ACK_AAD = b"aura-calendar-ack/1"
MAX_BYTES = 2 * 1024 * 1024
OFFLINE_AFTER = 18
STALE_AFTER = 1800


class CalendarSync:
    def __init__(self, directory, *, on_activity=None):
        self.directory = Path(directory)
        self.cache = self.directory / "calendar.snapshot"
        self.on_activity = on_activity
        self.lock = threading.Lock()
        self.challenge = secrets.token_hex(16)
        self.cipher = None
        self.events = []
        self.last_synced = None
        self.last_seen = None
        self.last_sent_at = 0
        self.persisted_at = 0
        self._base = None

        try:
            key = bytes.fromhex((self.directory / "calendar.key").read_text().strip())
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            if len(key) != 32:
                raise ValueError("expected 32-byte key")
            self.cipher = AESGCM(key)
        except FileNotFoundError:
            return
        except (ImportError, OSError, ValueError) as error:
            print(f"Calendar pairing unavailable: {type(error).__name__}", flush=True)
            return

        try:
            snapshot = self._decode(self.cache.read_bytes())
            self.events = self._validate_events(snapshot)
            self.last_synced = self.cache.stat().st_mtime
            self.persisted_at = self.last_synced
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            print("Unable to restore cached calendar snapshot", flush=True)

    def _decode(self, envelope):
        from cryptography.exceptions import InvalidTag

        if not 28 <= len(envelope) <= MAX_BYTES:
            raise ValueError("invalid snapshot size")
        try:
            snapshot = json.loads(self.cipher.decrypt(envelope[:12], envelope[12:], SNAPSHOT_AAD))
        except (InvalidTag, UnicodeError) as error:
            raise ValueError("invalid snapshot") from error
        if not isinstance(snapshot, dict) or type(snapshot.get("sent_at")) is not int:
            raise ValueError("invalid snapshot")
        return snapshot

    @staticmethod
    def _validate_events(snapshot):
        events = snapshot.get("events")
        if not isinstance(events, list):
            raise ValueError("invalid events")
        seen = set()
        for event in events:
            if not isinstance(event, dict) or any(
                not isinstance(event.get(field), str)
                for field in ("id", "title", "date", "start_time")
            ):
                raise ValueError("invalid event")
            if any(event.get(field) is not None and not isinstance(event[field], str)
                   for field in ("end_time", "project")):
                raise ValueError("invalid event")
            if not event["id"] or event["id"] in seen:
                raise ValueError("missing or duplicate calendar id")
            seen.add(event["id"])
            dt.date.fromisoformat(event["date"])
            for value in (event["start_time"], event.get("end_time")):
                if value:
                    dt.time.fromisoformat(value)
        return events

    def _save(self, envelope):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(envelope)
                output.flush()
                os.fsync(output.fileno())
                output.close()
                temporary.replace(self.cache)
            finally:
                temporary.unlink(missing_ok=True)

    def accept(self, envelope):
        snapshot = self._decode(envelope)
        sent_at = snapshot["sent_at"]
        heartbeat = "base" in snapshot
        if not heartbeat:
            events = self._validate_events(snapshot)
        with self.lock:
            now = time.time()
            if (snapshot.get("challenge") != self.challenge
                    or abs(sent_at - int(now * 1000)) > 120_000
                    or sent_at <= self.last_sent_at):
                raise ValueError("expired snapshot")
            if heartbeat:
                # Only a full snapshot accepted in this process establishes a base.
                # Never replace the offline cache with a heartbeat.
                if self._base is None or snapshot["base"] != self._base or "events" in snapshot:
                    raise ValueError("unknown snapshot base")
            else:
                if self.last_synced is None or events != self.events or now - self.persisted_at >= 300:
                    self._save(envelope)
                    self.persisted_at = now
                self.events = events
                self._base = envelope[:12].hex()
            self.last_synced = now
            self.last_seen = time.monotonic()
            self.last_sent_at = sent_at
        if self.on_activity is not None:
            try:
                self.on_activity()
            except Exception:
                pass
        nonce = secrets.token_bytes(12)
        return nonce + self.cipher.encrypt(nonce, envelope[:12], ACK_AAD)

    def status(self, *, private=False):
        with self.lock:
            online = self.last_seen is not None and time.monotonic() - self.last_seen < OFFLINE_AFTER
            age = max(0, int(time.time() - self.last_synced)) if self.last_synced is not None else None
            stale = bool(not online and age is not None and age >= STALE_AFTER)
            return {
                "configured": self.cipher is not None,
                "online": online,
                "stale": stale,
                "cache_age_seconds": age,
                "last_synced": (dt.datetime.fromtimestamp(self.last_synced, dt.timezone.utc).isoformat()
                                if self.last_synced is not None else None),
                "private": private,
                "events": [] if private else [event.copy() for event in self.events],
            }


class CalendarHTTP:
    """Exact-path HTTP hooks shared by the HDMI host and local verification server."""

    def calendar_private(self):
        return False

    def _calendar_reply(self, status, raw=b"", content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.path == "/api/timeline?challenge=1" and status == 200:
            self.send_header("X-Aura-Calendar-Heartbeat", "1")
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def _calendar_get(self):
        if self.path == "/api/timeline?challenge=1":
            if self.calendar_sync.cipher is None:
                self._calendar_reply(503)
            else:
                self._calendar_reply(200, self.calendar_sync.challenge.encode("ascii"))
            return True
        if self.path != "/api/timeline":
            return False
        host = self.headers.get("Host", "")
        local = any(host == name or host == f"{name}:{self.server.server_port}"
                    for name in ("localhost", "127.0.0.1"))
        if (self.client_address[0] != "127.0.0.1" or not local
                or self.headers.get("Origin") not in (None, f"http://{host}")
                or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")):
            self._calendar_reply(403)
            return True
        snapshot = self.calendar_sync.status(private=self.calendar_private())
        body = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
        self._calendar_reply(200, body, "application/json; charset=utf-8")
        return True

    def do_POST(self):
        if self.path != "/api/timeline":
            self._calendar_reply(404)
            return
        if self.calendar_sync.cipher is None:
            self._calendar_reply(503)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 28 <= size <= MAX_BYTES or self.headers.get("Content-Type") != "application/octet-stream":
                raise ValueError("invalid request")
            self.connection.settimeout(4)
            reply = self.calendar_sync.accept(self.rfile.read(size))
        except (ValueError, TimeoutError):
            self._calendar_reply(400)
        except OSError:
            self._calendar_reply(503)
        else:
            self._calendar_reply(200, reply, "application/octet-stream")

    def log_message(self, format_string, *args):
        if not self.path.startswith("/api/timeline"):
            super().log_message(format_string, *args)
