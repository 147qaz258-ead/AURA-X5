"""MGC3130 (DFRobot SEN0202) GestIC driver over I2C.

Protocol reference: Microchip DS40001718E "MGC3030/3130 GestIC Library Interface Description",
section 4.5 SENSOR_DATA_OUTPUT and table 4-10 (payload elements).
"""
from __future__ import annotations

import fcntl
import os
import struct
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

I2C_SLAVE = 0x0703
DEFAULT_BUS = 5
DEFAULT_ADDR = 0x42

MSG_SENSOR_DATA_OUTPUT = 0x91
MSG_SET_RUNTIME_PARAMETER = 0xA2

# DataOutputConfigMask bits (DS40001718E table 4-10)
MASK_DSP_STATUS = 1 << 0
MASK_GESTURE = 1 << 1
MASK_TOUCH = 1 << 2
MASK_AIRWHEEL = 1 << 3
MASK_POSITION = 1 << 4
MASK_NOISE_POWER = 1 << 5

# SystemInfo bits
SYS_POSITION_VALID = 1 << 0
SYS_AIRWHEEL_VALID = 1 << 1
SYS_RAW_DATA_VALID = 1 << 2
SYS_NOISE_POWER_VALID = 1 << 3
SYS_ENV_NOISE = 1 << 4
SYS_CLIPPING = 1 << 5
SYS_DSP_RUNNING = 1 << 7

# GestureInfo bits 7..0 (DS40001718E table 4-10)
GESTURE_NONE = 0
GESTURE_GARBAGE = 1
GESTURE_WEST_TO_EAST = 2  # left -> right
GESTURE_EAST_TO_WEST = 3  # right -> left
GESTURE_SOUTH_TO_NORTH = 4  # bottom -> top (up)
GESTURE_NORTH_TO_SOUTH = 5  # top -> bottom (down)
GESTURE_CIRCLE_CW = 6  # emitted only when AirWheel is disabled
GESTURE_CIRCLE_CCW = 7  # emitted only when AirWheel is disabled

GESTURE_NAMES = {
    GESTURE_NONE: "none",
    GESTURE_GARBAGE: "garbage",
    GESTURE_WEST_TO_EAST: "flick_right",
    GESTURE_EAST_TO_WEST: "flick_left",
    GESTURE_SOUTH_TO_NORTH: "flick_up",
    GESTURE_NORTH_TO_SOUTH: "flick_down",
    GESTURE_CIRCLE_CW: "circle_cw",
    GESTURE_CIRCLE_CCW: "circle_ccw",
}

# TouchInfo bits (DS40001718E table 4-10):
# bits 0..4 = touch electrode (South, West, North, East, Center)
# bits 5..9 = tap electrode   (South, West, North, East, Center)
# bits 10..14 = double-tap    (South, West, North, East, Center)
TOUCH_ELECTRODES = (
    (1 << 4, "center"),
    (1 << 2, "north"),
    (1 << 3, "east"),
    (1 << 0, "south"),
    (1 << 1, "west"),
)

TAP_ELECTRODES = (
    (1 << 9, "center"),
    (1 << 7, "north"),
    (1 << 8, "east"),
    (1 << 5, "south"),
    (1 << 6, "west"),
)

# Set_Runtime_Parameter ids
PARAM_AIRWHEEL = 0x90
PARAM_GESTURE_HMM = 0x85
PARAM_DATA_OUTPUT_ENABLE = 0xA0
PARAM_DATA_OUTPUT_LOCK = 0xA1

# AirWheel counter: 32 steps per full rotation
AIRWHEEL_STEPS = 32


@dataclass
class SensorFrame:
    seq: int
    timestamp: int
    system_info: int
    config_mask: int
    dsp_status: int = 0
    tx_freq_khz: int = 0
    gesture_word: int = 0
    touch: int = 0
    airwheel: int = 0
    x: int = 0
    y: int = 0
    z: int = 0
    raw: bytes = b""

    @property
    def position_valid(self) -> bool:
        return bool(self.system_info & SYS_POSITION_VALID)

    @property
    def airwheel_valid(self) -> bool:
        return bool(self.system_info & SYS_AIRWHEEL_VALID)

    @property
    def dsp_running(self) -> bool:
        return bool(self.system_info & SYS_DSP_RUNNING)

    @property
    def clipping(self) -> bool:
        return bool(self.system_info & SYS_CLIPPING)

    @property
    def gesture_id(self) -> int:
        return self.gesture_word & 0xFF

    @property
    def gesture_name(self) -> str:
        return GESTURE_NAMES.get(self.gesture_id, f"unknown_{self.gesture_id}")

    @property
    def has_gesture(self) -> bool:
        return self.gesture_id not in (GESTURE_NONE, GESTURE_GARBAGE)

    @property
    def airwheel_angle(self) -> int:
        return self.airwheel & 0x1F

    @property
    def airwheel_rotations(self) -> int:
        return (self.airwheel >> 5) & 0x07

    @property
    def touched_electrodes(self) -> List[str]:
        low = self.touch & 0x1F
        return [name for bit, name in TOUCH_ELECTRODES if low & bit]

    @property
    def tapped_electrodes(self) -> List[str]:
        return [name for bit, name in TAP_ELECTRODES if self.touch & bit]

    @property
    def touching(self) -> bool:
        return bool(self.touch & 0x7FFF)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "timestamp": self.timestamp,
            "system_info": hex(self.system_info),
            "config_mask": hex(self.config_mask),
            "dsp_running": self.dsp_running,
            "tx_freq_khz": self.tx_freq_khz,
            "position_valid": self.position_valid,
            "airwheel_valid": self.airwheel_valid,
            "gesture": self.gesture_name,
            "gesture_word": hex(self.gesture_word),
            "touch": hex(self.touch),
            "touched": self.touched_electrodes,
            "tapped": self.tapped_electrodes,
            "airwheel_angle": self.airwheel_angle,
            "airwheel_rotations": self.airwheel_rotations,
            "x": self.x,
            "y": self.y,
            "z": self.z,
        }


class MGC3130:
    """Protocol-correct MGC3130 driver: single-read frames, full decode, runtime config."""

    def __init__(self, bus: int = DEFAULT_BUS, addr: int = DEFAULT_ADDR):
        self.bus = bus
        self.addr = addr
        self._fd: Optional[int] = None
        self._seq = 0
        self.last_frame: Optional[SensorFrame] = None
        self.read_errors = 0

    def open(self) -> None:
        if self._fd is None:
            self._fd = os.open(f"/dev/i2c-{self.bus}", os.O_RDWR)
            fcntl.ioctl(self._fd, I2C_SLAVE, self.addr)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "MGC3130":
        self.open()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _read(self, n: int) -> bytes:
        self.open()
        assert self._fd is not None
        return os.read(self._fd, n)

    def _write(self, data: bytes) -> None:
        self.open()
        assert self._fd is not None
        os.write(self._fd, data)

    def set_runtime_parameter(self, param_id: int, arg0: int, arg1: int = 0) -> None:
        """Send Set_Runtime_Parameter (0xA2). Args are 32-bit little endian."""
        self._seq = (self._seq + 1) & 0xFF
        payload = struct.pack("<BB", 0x00, self._seq) + struct.pack("<B", MSG_SET_RUNTIME_PARAMETER)
        payload += struct.pack("<I", param_id) + struct.pack("<I", arg0) + struct.pack("<I", arg1)
        self._write(bytes([len(payload) + 1]) + payload)

    def enable_airwheel(self, enable: bool = True) -> None:
        value = 0x20 if enable else 0x00
        self.set_runtime_parameter(PARAM_AIRWHEEL, value, value)

    def enable_all_gestures(self) -> None:
        # Enable standard flicks (bits 1..4), circles (bits 5..6), and edge flicks (bits 24..27).
        mask = 0x0F00007F
        self.set_runtime_parameter(PARAM_GESTURE_HMM, mask, mask)

    def enable_data_output(self, mask: int) -> None:
        self.set_runtime_parameter(PARAM_DATA_OUTPUT_ENABLE, mask, 0xFFFFFFFF)

    def read_frame(self) -> Optional[SensorFrame]:
        """Read one Sensor_Data_Output frame in a single I2C transaction, or None if idle."""
        try:
            buf = self._read(64)
        except OSError:
            self.read_errors += 1
            return None
        if len(buf) < 8:
            return None
        size = buf[0]
        if size == 0:
            return None
        if size < 8 or size > len(buf) or buf[3] != MSG_SENSOR_DATA_OUTPUT:
            self.read_errors += 1
            return None
        return self.parse(buf[:size])

    @staticmethod
    def parse(body: bytes) -> Optional[SensorFrame]:
        if len(body) < 8 or body[3] != MSG_SENSOR_DATA_OUTPUT:
            return None
        config_mask = struct.unpack_from("<H", body, 4)[0]
        frame = SensorFrame(
            seq=body[2],
            timestamp=body[6],
            system_info=body[7],
            config_mask=config_mask,
            raw=bytes(body),
        )
        off = 8
        if config_mask & MASK_DSP_STATUS and len(body) >= off + 2:
            frame.dsp_status = body[off]
            frame.tx_freq_khz = body[off + 1]
            off += 2
        if config_mask & MASK_GESTURE and len(body) >= off + 4:
            frame.gesture_word = struct.unpack_from("<I", body, off)[0]
            off += 4
        if config_mask & MASK_TOUCH and len(body) >= off + 4:
            frame.touch = struct.unpack_from("<I", body, off)[0]
            off += 4
        if config_mask & MASK_AIRWHEEL and len(body) >= off + 2:
            frame.airwheel = struct.unpack_from("<H", body, off)[0]
            off += 2
        if config_mask & MASK_POSITION and len(body) >= off + 6:
            frame.x, frame.y, frame.z = struct.unpack_from("<HHH", body, off)
            off += 6
        return frame

    def poll(self, timeout: float = 0.0) -> Optional[SensorFrame]:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            frame = self.read_frame()
            if frame is not None:
                self.last_frame = frame
                return frame
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.003)
