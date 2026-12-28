"""AURA-X5 turntable control contract; RDK X5 native PWM and legacy serial.

A PWM interface is not position feedback. Native commissioning is explicit;
importing or starting the application never moves the turntable.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional
from threading import RLock


MIN_SAFE_ANGLE = 30
MAX_SAFE_ANGLE = 150
CENTER_ANGLE = 90
PWM_BOARD_PIN = 32
PWM_HZ = 50


def clamp_turntable_angle_float(angle_deg: float) -> float:
    """Clamp requested angle strictly within cable-safe range [30.0, 150.0] keeping sub-degree precision."""
    return max(float(MIN_SAFE_ANGLE), min(float(MAX_SAFE_ANGLE), float(angle_deg)))


def angle_to_duty(angle_deg: float) -> float:
    """Initial 1–2 ms calibration; supports sub-degree float angles for silky 50Hz easing."""
    return (1000.0 + clamp_turntable_angle_float(angle_deg) * 1000.0 / 180.0) / 200.0


class NativePWMBackend:
    """Explicitly commissioned PWM backend; factory injectable for offline tests."""

    _hardware_probe_cache: Optional[bool] = None

    def __init__(self, pwm_factory=None):
        self._factory = pwm_factory
        self._pwm = None
        self._lock = RLock()
        self.last_error = None
        self._active = False
        self._last_duty: Optional[float] = None

    @classmethod
    def probe_hardware_available(cls) -> bool:
        if cls._hardware_probe_cache is None:
            try:
                cls._hardware_probe_cache = (
                    Path('/sys/class/pwm/pwmchip0').exists()
                    and 'RDK X5' in Path('/proc/device-tree/model').read_text(errors='replace')
                )
            except OSError:
                cls._hardware_probe_cache = False
        return bool(cls._hardware_probe_cache)

    @property
    def available(self):
        if self._factory is not None:
            return True
        return self.probe_hardware_available()

    @property
    def active(self):
        return self._active

    def stop(self):
        with self._lock:
            if self._pwm is not None and self._active:
                try:
                    self._pwm.stop()
                finally:
                    self._active = False
                    self._last_duty = None

    def set_angle(self, angle):
        with self._lock:
            duty = angle_to_duty(angle)
            try:
                if self._pwm is None:
                    factory = self._factory
                    if factory is None:
                        import Hobot.GPIO as GPIO
                        GPIO.setmode(GPIO.BOARD)
                        factory = GPIO.PWM
                    self._pwm = factory(PWM_BOARD_PIN, PWM_HZ)
                    # Hobot.GPIO 0.0.2 enables before configuring duty in start().
                    self._pwm.ChangeDutyCycle(duty)
                    self._pwm.start(duty)
                    self._active = True
                    self._last_duty = duty
                else:
                    if self._active and self._last_duty is not None and abs(duty - self._last_duty) < 1e-6:
                        self.last_error = None
                        return True
                    self._pwm.ChangeDutyCycle(duty)
                    if not self._active:
                        self._pwm.start(duty)
                        self._active = True
                    self._last_duty = duty
                self.last_error = None
                return True
            except Exception as exc:
                self.stop()
                self.last_error = str(exc)
                return False

    def close(self):
        with self._lock:
            pwm, self._pwm = self._pwm, None
            self._active = False
            self._last_duty = None
            if pwm is not None:
                try:
                    pwm.stop()
                except Exception:
                    pass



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
    backend: str = 'serial'
    command_accepted: Optional[bool] = None
    actual_angle: Optional[int] = None
    feedback_available: bool = False
    interface_available: bool = False
    error: Optional[str] = None
    output_active: bool = False


class TurntableController:
    """Thread-safe non-blocking serial interface to V4 Arduino + MG996R base."""

    def __init__(self, port: Optional[str] = None, baud: int = 115200, writer: Optional[Callable[[str], None]] = None, *, backend: str = 'pwm', native_backend: Optional[NativePWMBackend] = None):
        self.backend = 'serial' if writer is not None or port is not None else backend
        if self.backend not in ('serial', 'pwm'):
            raise ValueError('Unsupported turntable backend')
        self._native = native_backend
        self._last_accepted = None
        self._error = None
        self.port = (port or auto_detect_arduino_port()) if self.backend == 'serial' else None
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
        # Compatibility field means command transport, not servo presence.
        return self._native is not None and self._native.available if self.backend == 'pwm' else (self._writer is not None or self._ser is not None)

    def _send(self, raw_cmd: str) -> bool:
        self.last_command = raw_cmd.strip()
        self.sent_history.append(self.last_command)
        if len(self.sent_history) > 256:
            del self.sent_history[:-200]
        self._last_accepted = False
        self._error = None
        if self.backend == 'pwm':
            if self._native is None:
                self._error = 'Native PWM awaiting physical commissioning'
                return False
            if raw_cmd.strip() == 'PING':
                self._last_accepted = self._native.available
            elif raw_cmd.strip() == 'NOD':
                self._error = 'Nod motion not commissioned for native turntable'
                return False
            else:
                self._last_accepted = self._native.set_angle(self.target_angle)
            self._error = self._native.last_error
            return self._last_accepted
        try:
            if self._writer is not None:
                self._writer(raw_cmd)
                self._last_accepted = True
            elif self._ser is not None:
                self._ser.write(raw_cmd.encode('ascii'))
                self._ser.flush()
                self._last_accepted = True
            else:
                self._error = 'Serial transport unavailable'
        except Exception as exc:
            self._error = str(exc)
        return self._last_accepted

    def set_angle(self, angle_deg: float) -> float:
        if self.backend == 'pwm':
            safe_f = round(clamp_turntable_angle_float(angle_deg), 2)
            self.target_angle = safe_f
            self._send(f"ANGLE:{safe_f:.2f}\n")
            return safe_f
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

    def stop_output(self):
        if self.backend != 'pwm':
            raise RuntimeError('Stop output is only supported for native PWM')
        if self._native is not None:
            self._native.stop()
        self.last_command = 'STOP'
        self._last_accepted = None
        self._error = None

    def status(self) -> TurntableStatus:
        if self.backend == 'serial':
            iface_avail = self.is_connected
        elif self._native is not None:
            iface_avail = bool(self._native.available)
        else:
            iface_avail = NativePWMBackend.probe_hardware_available()
        return TurntableStatus(
            connected=self.is_connected,
            port=self.port,
            target_angle=self.target_angle,
            last_command=self.last_command,
            backend=self.backend,
            command_accepted=self._last_accepted,
            interface_available=iface_avail,
            error=self._error,
            output_active=(self._native.active if self.backend == 'pwm' and self._native is not None else False),
        )
