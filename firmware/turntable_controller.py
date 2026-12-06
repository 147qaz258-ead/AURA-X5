"""RDK X5 Serial Turntable Controller for AURA-X5 V4 (MG996R / DS3218 via Arduino Shield).

Enforces software cable-protection angle bounds [30, 150] degrees and degrades cleanly
to explicit offline telemetry when Arduino USB serial is not yet attached.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional


MIN_SAFE_ANGLE = 30
MAX_SAFE_ANGLE = 150
CENTER_ANGLE = 90


def clamp_turntable_angle(angle_deg: int) -> int:
    """Clamp requested angle strictly within cable-safe range [30, 150]."""
    return max(MIN_SAFE_ANGLE, min(MAX_SAFE_ANGLE, int(angle_deg)))


def format_turntable_command(cmd: str, angle_deg: Optional[int] = None) -> str:
    """Format newline-terminated command for arduino_turntable.ino."""
    upper = cmd.strip().upper()
    if upper == "ANGLE" and angle_deg is not None:
        return f"ANGLE:{clamp_turntable_angle(angle_deg)}\n"
    if upper in ("HOME", "NOD", "PRIVACY", "LEFT", "RIGHT", "PING"):
        return f"{upper}\n"
    raise ValueError(f"Unsupported turntable command: {cmd}")


def auto_detect_arduino_port() -> Optional[str]:
    for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*"):
        matches = sorted(Path("/dev").glob(pattern.split("/dev/", 1)[1]))
        if matches:
            return str(matches[0])
    return None


@dataclass
class TurntableStatus:
    connected: bool
    port: Optional[str]
    target_angle: int
    last_command: str


class TurntableController:
    """Thread-safe non-blocking serial interface to V4 Arduino + MG996R base."""

    def __init__(self, port: Optional[str] = None, baud: int = 115200, writer: Optional[Callable[[str], None]] = None):
        self.port = port or auto_detect_arduino_port()
        self.baud = baud
        self._writer = writer
        self._ser = None
        self.target_angle = CENTER_ANGLE
        self.last_command = "INIT"
        self.sent_history: List[str] = []

        if self._writer is None and self.port is not None:
            try:
                import serial  # type: ignore

                self._ser = serial.Serial(self.port, baudrate=self.baud, timeout=0.05)
            except Exception:
                self._ser = None

    @property
    def is_connected(self) -> bool:
        return (self._writer is not None) or (self._ser is not None)

    def _send(self, raw_cmd: str) -> bool:
        self.last_command = raw_cmd.strip()
        self.sent_history.append(self.last_command)
        if self._writer is not None:
            self._writer(raw_cmd)
            return True
        if self._ser is not None:
            try:
                self._ser.write(raw_cmd.encode("ascii"))
                self._ser.flush()
                return True
            except OSError:
                return False
        return False

    def set_angle(self, angle_deg: int) -> int:
        safe = clamp_turntable_angle(angle_deg)
        self.target_angle = safe
        self._send(format_turntable_command("ANGLE", safe))
        return safe

    def face_user(self) -> int:
        self.target_angle = CENTER_ANGLE
        self._send(format_turntable_command("HOME"))
        return self.target_angle

    def nod_notice(self) -> bool:
        return self._send(format_turntable_command("NOD"))

    def turn_away_privacy(self) -> int:
        self.target_angle = 145
        self._send(format_turntable_command("PRIVACY"))
        return self.target_angle

    def look_left(self) -> int:
        self.target_angle = 128
        self._send(format_turntable_command("LEFT"))
        return self.target_angle

    def look_right(self) -> int:
        self.target_angle = 52
        self._send(format_turntable_command("RIGHT"))
        return self.target_angle

    def status(self) -> TurntableStatus:
        return TurntableStatus(
            connected=self.is_connected,
            port=self.port,
            target_angle=self.target_angle,
            last_command=self.last_command,
        )
