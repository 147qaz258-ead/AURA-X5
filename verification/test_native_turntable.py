import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from firmware.turntable_controller import NativePWMBackend, TurntableController, angle_to_duty


class FakePWM:
    def __init__(self):
        self.events = []
    def ChangeDutyCycle(self, duty):
        self.events.append(('duty', duty))
    def start(self, duty):
        self.events.append(('start', duty))
    def stop(self):
        self.events.append(('stop',))


class NativeTurntableTests(unittest.TestCase):
    def test_uncommissioned_is_not_connected(self):
        ctrl = TurntableController()
        self.assertEqual(ctrl.backend, 'pwm')
        self.assertFalse(ctrl.is_connected)
        self.assertIsNone(ctrl.status().command_accepted)
        ctrl.face_user()
        self.assertFalse(ctrl.status().command_accepted)
        self.assertIsNone(ctrl.status().actual_angle)
        self.assertFalse(ctrl.status().feedback_available)

    def test_pwm_sequence_and_limits_with_fake_only(self):
        pwm = FakePWM()
        created = []
        def factory(pin, hz):
            created.append((pin, hz))
            return pwm
        backend = NativePWMBackend(factory)
        ctrl = TurntableController(native_backend=backend)
        self.assertEqual(pwm.events, [])
        ctrl.face_user()
        self.assertEqual(created, [(32, 50)])
        self.assertEqual(pwm.events, [('duty', 7.5), ('start', 7.5)])
        ctrl.set_angle(120)
        self.assertAlmostEqual(pwm.events[-1][1], 8.333333333, places=6)
        self.assertTrue(ctrl.status().command_accepted)
        self.assertIsNone(ctrl.status().actual_angle)
        self.assertEqual(ctrl.set_angle(180), 150)
        self.assertAlmostEqual(pwm.events[-1][1], angle_to_duty(150))
        backend.close()
        self.assertEqual(pwm.events[-1], ('stop',))

    def test_error_not_reported_as_success(self):
        def factory(pin, hz):
            raise RuntimeError('test transport failure')
        ctrl = TurntableController(native_backend=NativePWMBackend(factory))
        ctrl.face_user()
        self.assertFalse(ctrl.status().command_accepted)
        self.assertIn('test transport failure', ctrl.status().error)

    def test_legacy_writer_contract(self):
        sent = []
        ctrl = TurntableController(writer=sent.append)
        ctrl.set_angle(10)
        ctrl.nod_notice()
        ctrl.turn_away_privacy()
        ctrl.face_user()
        self.assertEqual(sent, ['ANGLE:30\n', 'NOD\n', 'PRIVACY\n', 'HOME\n'])


if __name__ == '__main__':
    unittest.main()
