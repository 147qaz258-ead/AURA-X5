import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from firmware.turntable_controller import NativePWMBackend, TurntableController
from firmware.servo_manual import ManualServo


class FakePWM:
    def __init__(self):
        self.events = []
    def ChangeDutyCycle(self, duty):
        self.events.append(("duty", duty))
    def start(self, duty):
        self.events.append(("start", duty))
    def stop(self):
        self.events.append(("stop",))


class ManualServoTests(unittest.TestCase):
    def setUp(self):
        self.pwm = FakePWM()
        self.ctrl = TurntableController(native_backend=NativePWMBackend(lambda p, f: self.pwm))
        self.manual = ManualServo(self.ctrl)

    def test_explicit_angle_and_stop(self):
        self.assertEqual(self.pwm.events, [])
        code, result = self.manual.command({"action": "angle", "angle": 120})
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["status"]["actual_angle"])
        self.assertEqual(self.manual.command({"action": "stop"})[0], 200)
        self.assertEqual(self.pwm.events[-1], ("stop",))

    def test_presets(self):
        for action, angle in [("left", 105), ("center", 90), ("right", 75)]:
            code, reply = self.manual.command({"action": action})
            self.assertEqual(code, 200)
            self.assertEqual(reply["status"]["target_angle"], angle)

    def test_invalid_angles_do_not_emit_pwm(self):
        for angle in (0, 151, True, "90", None):
            self.assertEqual(self.manual.command({"action": "angle", "angle": angle})[0], 400)
        self.assertEqual(self.pwm.events, [])

    def test_uncommissioned_and_locked(self):
        m = ManualServo(TurntableController())
        self.assertEqual(m.command({"action": "center"})[0], 409)
        m = ManualServo(self.ctrl, blocked=lambda: True)
        self.assertEqual(m.command({"action": "center"})[0], 409)
        self.assertEqual(self.pwm.events, [])


if __name__ == "__main__":
    unittest.main()
