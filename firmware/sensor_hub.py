"""Unified Sensor & Control Hub for AURA-X5 on RDK X5.
Probes real hardware buses (I2C-5, UART ttyS1, GPIO) without fabricating missing sensors.
"""
from dataclasses import dataclass, asdict
from typing import Dict, Optional
import os
from pathlib import Path
from dataclasses import field


@dataclass
class HardwareTelemetry:
    i2c_vl53l1x: bool = False
    i2c_sht40: bool = False
    i2c_ina219: bool = False
    uart_radar_ld2410c: bool = False
    uart_port_available: bool = False
    camera_video_nodes: list = field(default_factory=list)
    camera_status: str = 'unverified'
    hdmi_connected: bool = False
    hdmi_modes: list = field(default_factory=list)
    usb_touch_enumerated: bool = False
    i2c_0_available: bool = False
    i2c_5_available: bool = False
    hid_keyboard_ready: bool = False
    hid_mouse_ready: bool = False
    user_present: Optional[bool] = None
    radar_dist_cm: Optional[int] = None
    ambient_temp_c: Optional[float] = None
    ambient_rh_pct: Optional[float] = None
    power_mw: Optional[float] = None

    def to_dict(self) -> Dict:
        return asdict(self)


def probe_connected_hardware() -> HardwareTelemetry:
    """Detect which physical peripherals are currently attached on RDK X5."""
    tel = HardwareTelemetry()
    tel.hid_keyboard_ready = os.path.exists("/dev/hidg0")
    tel.hid_mouse_ready = os.path.exists("/dev/hidg1")

    # Probe I2C-5 addresses if smbus2 is available
    try:
        import smbus2  # type: ignore
        bus = smbus2.SMBus(5)
        for attr, addr in (("i2c_vl53l1x", 0x29), ("i2c_ina219", 0x40), ("i2c_sht40", 0x44)):
            try:
                bus.read_byte(addr)
                setattr(tel, attr, True)
            except OSError:
                pass
        bus.close()
    except Exception:
        pass

    # A bus node is not proof of peripheral communication.
    tel.uart_port_available = os.path.exists('/dev/ttyS1')
    tel.i2c_0_available = os.path.exists('/dev/i2c-0')
    tel.i2c_5_available = os.path.exists('/dev/i2c-5')
    tel.camera_video_nodes = [str(p) for p in sorted(Path('/dev').glob('video*'))]
    tel.camera_status = 'video_nodes_present_unverified' if tel.camera_video_nodes else 'no_v4l2_node_camera_unverified'
    for connector in Path('/sys/class/drm').glob('card*-HDMI-*'):
        try:
            if (connector / 'status').read_text().strip() == 'connected':
                tel.hdmi_connected = True
                tel.hdmi_modes.extend((connector / 'modes').read_text().splitlines())
        except OSError:
            continue
    try:
        blocks = Path('/proc/bus/input/devices').read_text(errors='replace').split('\n\n')
        tel.usb_touch_enumerated = any('Vendor=0eef Product=0005' in b and 'event' in b for b in blocks)
    except OSError:
        pass
    return tel
