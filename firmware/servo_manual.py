"""Manual bench-control contract. Uses an already commissioned controller only."""
from dataclasses import asdict
from threading import RLock


class ManualServo:
    def __init__(self, controller, blocked=lambda: False):
        self.controller = controller
        self.blocked = blocked
        self.lock = RLock()

    def status(self):
        with self.lock:
            return asdict(self.controller.status())

    def command(self, payload):
        with self.lock:
            if not isinstance(payload, dict):
                return 400, {"ok": False, "error": "Invalid command"}
            action = payload.get("action")
            angle = payload.get("angle")
            if action == "angle":
                if type(angle) is not int or not 30 <= angle <= 150:
                    return 400, {"ok": False, "error": "Angle must be an integer from 30 to 150"}
            elif action not in ("left", "right", "center", "stop"):
                return 400, {"ok": False, "error": "Unsupported command"}
            if action == "stop":
                self.controller.stop_output()
                return 200, {"ok": True, "status": self.status()}
            if self.blocked() or not self.controller.is_connected:
                return 409, {"ok": False, "error": "Controller not commissioned or locked", "status": self.status()}
            if action == "angle":
                self.controller.set_angle(angle)
            elif action == "left":
                self.controller.set_angle(105)
            elif action == "right":
                self.controller.set_angle(75)
            else:
                self.controller.face_user()
            state = self.status()
            ok = state["command_accepted"] is True
            return (200 if ok else 503), {"ok": ok, "status": state, "error": state["error"]}
