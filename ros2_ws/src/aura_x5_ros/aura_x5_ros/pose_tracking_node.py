"""ROS 2 Humble node `/aura_pose_tracking_node` for RDK X5 (Phase 3).

Consumes 17-keypoint pose observations (from YOLO11-Pose BPU pipeline) and publishes:
  - `/aura/user_pose`: JSON envelope with head offset, MG996R target angle, slouch alert, and wave gesture.
"""
import json
from typing import Optional

from aura_x5_ros.contracts import (
    TOPIC_USER_POSE,
    decode_json,
    encode_json,
    ensure_firmware_on_path,
    now_ns,
)

ensure_firmware_on_path()
from bpu_pose_clip import PoseTracker  # type: ignore  # noqa: E402


def main(args: Optional[list] = None) -> None:
    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import String

    class AuraPoseTrackingNode(Node):
        def __init__(self) -> None:
            super().__init__("aura_pose_tracking_node")
            self.declare_parameter("slouch_alert_sec", 180.0)
            slouch_sec = float(self.get_parameter("slouch_alert_sec").value)
            self.tracker = PoseTracker(slouch_alert_sec=slouch_sec)
            self.pub_pose = self.create_publisher(String, TOPIC_USER_POSE, 10)
            self.sub_kp = self.create_subscription(String, "/aura/raw_keypoints", self._on_keypoints, 10)
            self.get_logger().info(f"aura_pose_tracking_node ready (slouch_alert_sec={slouch_sec})")

        def _on_keypoints(self, msg: String) -> None:
            try:
                data = decode_json(msg.data)
            except (ValueError, json.JSONDecodeError) as exc:
                self.get_logger().warning(f"Invalid keypoints payload: {exc}")
                return
            obs = self.tracker.analyze_keypoints(
                data.get("keypoints"),
                frame_width=int(data.get("width", 640)),
                frame_height=int(data.get("height", 480)),
            )
            out = String()
            out.data = encode_json({"ts_ns": now_ns(), **obs.to_dict()})
            self.pub_pose.publish(out)

    rclpy.init(args=args)
    node = AuraPoseTrackingNode()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
