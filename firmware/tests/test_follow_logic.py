"""Logic tests for the face-follow control chain (no hardware required).

Run:  python tests/test_follow_logic.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from face_follow.types import Face
from face_follow.target_tracker import TargetTracker
from face_follow.follow_controller import FollowConfig, FollowController

W, H = 320, 240
failures = []
T0 = 10.0  # start well past the controller's minimum control period


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name} {detail}")
        failures.append(name)


def face_at(cx: float, cy: float = 120, size: int = 60, score: float = 0.9) -> Face:
    return Face(int(cx - size / 2), int(cy - size / 2), size, size, score)


def base_cfg(**kw) -> FollowConfig:
    """Config with lock confirmation disabled so single updates are testable."""
    params = dict(enabled=True, deadzone=0.10, gain_deg=12.0, max_step_deg=3.0,
                  min_period_s=0.1, recenter_after_s=0.0, invert=False, lock_hits=1)
    params.update(kw)
    return FollowConfig(**params)


print("== TargetTracker ==")
tr = TargetTracker(W, H, lost_timeout=3.0)

out = tr.update([], now=T0)
check("空画面保持搜索", out.state == "searching" and out.track is None)

out = tr.update([face_at(40), face_at(170)], now=T0 + 1)
check("优先锁定正前方人脸", out.state == "locked" and abs(out.track.cx - 170) < 1, f"cx={out.track.cx}")
first_id = out.track.track_id

out = tr.update([face_at(180)], now=T0 + 1.5)
check("同一目标连续跟踪", out.track is not None and out.track.track_id == first_id)
check("中心坐标平滑后仍接近真实值", abs(out.track.cx - 180) < 12, f"cx={out.track.cx}")

out = tr.update([face_at(300), face_at(310, cy=200)], now=T0 + 2)
check("多目标时不抢夺锁定", out.track is not None and out.track.track_id == first_id)

out = tr.update([face_at(290)], now=T0 + 2.5)
check("单人快速移动保持同一 ID",
      out.state == "locked" and out.track.track_id == first_id and abs(out.track.raw_cx - 290) < 1,
      f"state={out.state} raw_cx={out.track.raw_cx if out.track else None}")

out = tr.update([], now=T0 + 3)
check("短暂消失保留跟踪状态", out.state == "lost" and out.track is not None and out.track.lost)

out = tr.update([face_at(280)], now=T0 + 4)
check("重新出现恢复跟踪且 ID 不变",
      out.state == "locked" and out.track.track_id == first_id)

tr.update([], now=T0 + 5)
out = tr.update([], now=T0 + 9)
check("超时后放弃旧目标", out.state == "searching" and out.track is None)


print("== FollowController ==")
fc = FollowController(base_cfg())
fc.set_angle(90)
trk = TargetTracker(W, H)

out = trk.update([face_at(160)], now=T0)
res = fc.step(out, W, now=T0)
check("中心死区内不发送命令", res is None and fc.state == "deadzone" and fc.angle == 90,
      f"res={res} state={fc.state} angle={fc.angle}")

# direction: face right -> angle up, face left -> angle down
out = trk.update([face_at(300)], now=T0 + 1)
out.track.cx = 300
res = fc.step(out, W, now=T0 + 1)
check("人脸偏右时角度增大", res is not None and res > 90, f"res={res}")
check("单次步进不超过限速", 0 < fc.last_step <= 3.0 + 1e-6, f"step={fc.last_step}")

fc_left = FollowController(base_cfg())
fc_left.set_angle(90)
trk_left = TargetTracker(W, H)
o_left = trk_left.update([face_at(160)], now=T0)
o_left = trk_left.update([face_at(20)], now=T0 + 1)
o_left.track.cx = 20
r_left = fc_left.step(o_left, W, now=T0 + 1)
check("人脸偏左时角度减小", r_left is not None and r_left < 90, f"res={r_left}")

# the two directions must be opposite, not the same magnitude
check("左右方向相反", fc.last_step > 0 and fc_left.last_step < 0,
      f"right={fc.last_step} left={fc_left.last_step}")

# invert mirrors both directions
fc_inv = FollowController(base_cfg(invert=True))
fc_inv.set_angle(90)
trk_inv = TargetTracker(W, H)
o_inv = trk_inv.update([face_at(300)], now=T0)
o_inv.track.cx = 300
r_inv = fc_inv.step(o_inv, W, now=T0)
check("方向反转生效", r_inv is not None and r_inv < 90, f"res={r_inv}")

# mechanical limits
for i in range(300):
    out.track.cx = 319
    fc.step(out, W, now=T0 + 2 + i)
check("角度被限制在机械上限内", fc.angle <= fc.config.max_angle, f"angle={fc.angle}")

fc_low = FollowController(base_cfg())
fc_low.set_angle(90)
trk_low = TargetTracker(W, H)
o_low = trk_low.update([face_at(10)], now=T0)
o_low.track.cx = 10
for i in range(300):
    o_low.track.cx = 10
    fc_low.step(o_low, W, now=T0 + i)
check("角度被限制在机械下限内", fc_low.angle >= fc_low.config.min_angle, f"angle={fc_low.angle}")

# lock confirmation: a brand-new track must not move the head yet
fc_lock = FollowController(base_cfg(lock_hits=3))
fc_lock.set_angle(90)
trk_lock = TargetTracker(W, H)
o_lock = trk_lock.update([face_at(300)], now=T0)
o_lock.track.cx = 300
r_lock = fc_lock.step(o_lock, W, now=T0)
check("锁定确认前不发命令", r_lock is None and fc_lock.state == "acquiring", f"res={r_lock} state={fc_lock.state}")
trk_lock.update([face_at(300)], now=T0 + 1)
trk_lock.update([face_at(300)], now=T0 + 2)
o_lock = trk_lock.update([face_at(300)], now=T0 + 3)
o_lock.track.cx = 300
r_lock2 = fc_lock.step(o_lock, W, now=T0 + 3)
check("连续检测确认后开始跟随", r_lock2 is not None and r_lock2 > 90, f"res={r_lock2}")

# target lost -> hold position, no sweep
fc3 = FollowController(base_cfg())
fc3.set_angle(120)
trk3 = TargetTracker(W, H, lost_timeout=3.0)
o3 = trk3.update([face_at(160)], now=T0)
fc3.step(o3, W, now=T0)
o3 = trk3.update([], now=T0 + 1)
r3 = fc3.step(o3, W, now=T0 + 1)
check("目标丢失时保持姿态不动", r3 is None and fc3.angle == 120 and fc3.state == "lost",
      f"res={r3} angle={fc3.angle} state={fc3.state}")

# disabled -> no commands at all
fc4 = FollowController(base_cfg(enabled=False))
trk4 = TargetTracker(W, H)
o4 = trk4.update([face_at(300)], now=T0)
check("关闭跟随时不发命令", fc4.step(o4, W, now=T0) is None and fc4.state == "disabled")

# min period blocks back-to-back commands
fc5 = FollowController(base_cfg(min_period_s=0.5))
trk5 = TargetTracker(W, H)
o5 = trk5.update([face_at(300)], now=T0)
o5.track.cx = 300
first = fc5.step(o5, W, now=T0)
second = fc5.step(o5, W, now=T0 + 0.1)
check("最小控制周期抑制连续命令", first is not None and second is None,
      f"first={first} second={second}")

# recentre after long loss (even when tracker has already expired after lost_timeout)
fc6 = FollowController(base_cfg(recenter_after_s=2.0, recenter_step_deg=1.5))
fc6.set_angle(120)
trk6 = TargetTracker(W, H, lost_timeout=1.5)
o6 = trk6.update([face_at(160)], now=T0)
fc6.step(o6, W, now=T0)
o6 = trk6.update([], now=T0 + 1)
r6_hold = fc6.step(o6, W, now=T0 + 1)
check("短暂丢失阶段不提前回中", r6_hold is None and fc6.angle == 120)
o6 = trk6.update([], now=T0 + 4)  # tracker expired -> searching, track=None
r6 = fc6.step(o6, W, now=T0 + 4)
check("长时间丢失（含过期回到搜索态）后缓慢回中", r6 is not None and r6 < 120 and fc6.state == "recentring", f"res={r6} state={fc6.state}")

# sensitivity scales the step but the rate limit still caps it
fc7 = FollowController(base_cfg(sensitivity=2.5, max_step_deg=4.0))
fc7.set_angle(90)
trk7 = TargetTracker(W, H)
o7 = trk7.update([face_at(310)], now=T0)
o7.track.cx = 310
fc7.step(o7, W, now=T0)
check("高灵敏度仍受步进上限约束", fc7.last_step <= 4.0 + 1e-6, f"step={fc7.last_step}")

# defaults
defaults = FollowConfig()
check("默认方向为标定结果", defaults.invert is False)
check("默认需要连续检测确认", defaults.lock_hits >= 2)

print("== 画面方向与倾斜矫正 ==")
from face_follow.camera_manager import CameraManager, rotate_image, transform_image  # noqa: E402

cam = CameraManager(rotate=0)
check("默认不旋转", cam.rotate == 0 and cam.tilt_deg == 0.0 and cam.flip_h is False)
check("非法角度回退到 0", cam.set_rotate(45) == 0)
check("360 等价 0", cam.set_rotate(360) == 0)
check("接受 90", cam.set_rotate(90) == 90)
check("字符串角度可解析", cam.set_rotate("270") == 270)
check("倾斜角限制在 [-45, 45]", cam.set_tilt(80) == 45.0 and cam.set_tilt(-90) == -45.0)
cam.set_orientation(rotate=270, tilt_deg=-12.5, flip_h=True)
st = cam.status()
check("status 暴露 rotate/tilt_deg/flip_h", st["rotate"] == 270 and st["tilt_deg"] == -12.5 and st["flip_h"] is True, f"st={st}")

try:
    import numpy as np  # noqa: E402
    import cv2  # noqa: F401,E402
except ImportError:
    print("  SKIP  图像旋转方向检查（需要 cv2/numpy，在 RDK X5 上运行）")
else:
    # a 2x3 marker image: clockwise rotation must move the top-left pixel to the top-right
    marker = np.zeros((2, 3, 3), dtype=np.uint8)
    marker[0, 0] = 255
    r90 = rotate_image(marker, 90)
    check("90° 顺时针后尺寸为 3x2", r90.shape[:2] == (3, 2), f"shape={r90.shape}")
    check("90° 顺时针：左上角像素移到右上角", int(r90[0, 1, 0]) == 255, f"got {r90[0,1,0]}")
    r270 = rotate_image(marker, 270)
    check("270° 顺时针：左上角像素移到左下角", int(r270[2, 0, 0]) == 255, f"got {r270[2,0,0]}")
    check("180° 尺寸不变", rotate_image(marker, 180).shape[:2] == (2, 3))
    check("0° 原样返回", rotate_image(marker, 0) is marker)

    # fine tilt check: a dot at top-centre rotated +30 deg clockwise moves to the right half
    canvas = np.zeros((101, 101, 3), dtype=np.uint8)
    cv2.circle(canvas, (50, 20), 4, (255, 255, 255), -1)
    tilted = transform_image(canvas, rotate=0, tilt_deg=30.0, flip_h=False)
    ys, xs = np.where(tilted[:, :, 0] > 128)
    check("正倾斜角(+30°)顺时针旋转：上方亮斑向右移", len(xs) > 0 and float(xs.mean()) > 58.0, f"mean_x={xs.mean() if len(xs) else None}")

    flipped = transform_image(canvas, rotate=0, tilt_deg=30.0, flip_h=True)
    ys2, xs2 = np.where(flipped[:, :, 0] > 128)
    check("水平镜像：右侧亮斑翻转到左侧", len(xs2) > 0 and float(xs2.mean()) < 42.0, f"mean_x={xs2.mean() if len(xs2) else None}")

print()
if failures:
    print(f"FAILED: {len(failures)} -> {failures}")
    sys.exit(1)
print("ALL LOGIC TESTS PASSED")
