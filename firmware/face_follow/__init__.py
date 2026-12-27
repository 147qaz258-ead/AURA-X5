"""AURA-X5 face follow package: camera -> detection -> tracking -> servo closed loop.

Hardware-dependent modules (camera, detector, service, HTTP) are imported lazily
so the pure logic modules can be tested without OpenCV or a serial port.
"""

from .types import Face
from .target_tracker import TargetTracker
from .follow_controller import FollowController, FollowConfig
from .servo_controller import ServoController
from .camera_controller import CameraController, POLICY_AGENT_ONLY, POLICY_ALWAYS_ON

_LAZY = {
    "CameraManager": ".camera_manager",
    "FaceDetector": ".face_detector",
    "FaceFollowService": ".face_follow_service",
    "FaceFollowHTTP": ".web_dashboard",
}

__all__ = [
    "Face",
    "TargetTracker",
    "FollowController",
    "FollowConfig",
    "ServoController",
    "CameraController",
    "POLICY_AGENT_ONLY",
    "POLICY_ALWAYS_ON",
    "CameraManager",
    "FaceDetector",
    "FaceFollowService",
    "FaceFollowHTTP",
]


def __getattr__(name):
    if name in _LAZY:
        import importlib

        module = importlib.import_module(_LAZY[name], __name__)
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
