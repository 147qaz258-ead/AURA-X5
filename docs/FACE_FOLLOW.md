# AURA-X5 自动人脸跟随

RDK X5 读取 YB-MEV04 摄像头真实画面，检测并锁定用户人脸，通过视觉闭环驱动水平舵机，让桌面机器人持续面朝用户。

## 1. 实际链路

```
YB-MEV04 (ESP32-S3 + GC2145)
   └─ CH341 USB-UART (1a86:7522) → /dev/ttyUSB0 @ 460800 8N1
        └─ WHCM 帧流（摄像头主动推送，无需握手）
             └─ CameraManager ── JPEG 320×240
                  └─ FaceDetector (OpenCV YuNet)
                       └─ TargetTracker（锁定 + 平滑 + 丢失保持）
                            └─ FollowController（死区 / 限速 / 限幅）
                                 └─ ServoController（唯一 PWM 所有者）
                                      └─ 物理 32 号引脚 50Hz PWM → 舵机
```

摄像头不是 UVC 设备，因此没有 `/dev/video0`；图像走 UART 通道。

## 2. 协议

WHCM 帧格式（小端）：

| 字段 | 长度 | 说明 |
|---|---|---|
| magic | 4 B | `b"WHCM"` |
| length | uint32 | JPEG 负载长度，500–60000 |
| checksum | uint16 | Fletcher-251（s1 初值 0x1234，模 251） |
| payload | length | JPEG，`ffd8` 开头 `ffd9` 结尾 |

实测：320×240，约 4.7 fps，单帧 3–8 KB，校验失败帧 0。

## 3. 模块

| 模块 | 文件 | 职责 |
|---|---|---|
| CameraManager | `firmware/face_follow/camera_manager.py` | 串口采集、WHCM 解析、帧率/延迟统计 |
| FaceDetector | `firmware/face_follow/face_detector.py` | YuNet 人脸框（无模型时降级 Haar） |
| TargetTracker | `firmware/face_follow/target_tracker.py` | 目标锁定、关联、平滑、丢失保持 |
| FollowController | `firmware/face_follow/follow_controller.py` | 偏差→角度增量，死区/限速/限幅 |
| ServoController | `firmware/face_follow/servo_controller.py` | 舵机唯一所有者与模式仲裁 |
| FaceFollowService | `firmware/face_follow/face_follow_service.py` | 后台主循环、标注帧渲染、延迟测量 |
| DirectionCalibrator | `firmware/face_follow/calibration.py` | 用人脸作参考自动标定左右方向 |
| WebDashboard | `firmware/face_follow/web_dashboard.py` | HTTP 路由（挂进 hdmi_server） |

数据接口：

- `CameraManager.get_frame() -> Frame(jpeg, seq, captured_at, width, height)`
- `FaceDetector.detect(jpeg) -> List[Face(x, y, w, h, score)]`
- `TargetTracker.update(faces, now) -> TrackerOutput(track, candidates, state, lost_for)`
- `FollowController.step(tracker_out, frame_width, now) -> Optional[float]`

逻辑模块（types / target_tracker / follow_controller / servo_controller）不依赖 OpenCV 和串口，可离线测试。

## 4. 控制算法

舵机没有位置反馈，因此采用**增量式视觉闭环**：每次控制周期根据人脸偏差产生一个小幅角度增量，不假设舵机到达了上一条命令。

| 参数 | 默认值 | 说明 |
|---|---|---|
| `deadzone` | 0.10 | 归一化偏差死区，约 ±16 px |
| `gain_deg` | 12.0 | 单位归一化偏差对应的角度增量 |
| `max_step_deg` | 3.0 | 单次最大步进（4.7 fps 下约 14°/s） |
| `min_period_s` | 0.22 | 最小控制周期，抑制连续命令 |
| `lock_hits` | 3 | 连续检测确认次数，防止单帧误检带动舵机 |
| `min_angle` / `max_angle` | 30 / 150 | 机械限位（线缆安全） |
| `invert` | **False** | 方向标定结果，见下 |
| `recenter_after_s` | 6.0 | 丢失超过该时长后缓慢回中，0 表示禁用 |
| `lost_timeout` | 3.0 | 跟踪器保留丢失目标的时间 |

步进带符号：人脸偏右（offset > 0）角度增大，人脸偏左角度减小，`invert` 整体取反。

行为：

- 偏差在死区内：不发命令，舵机保持力矩。
- 新目标需连续 `lock_hits` 次检测确认后才开始转动。
- 目标短暂消失：保持当前角度，不扫动。
- 目标重新出现：恢复同一 track_id 继续跟踪。
- 长时间丢失：每步 1.5° 缓慢回中。
- 单人快速移动（单候选、跳变 ≤ 198 px）：视为同一目标，不判丢失。
- 多个候选：只在关联距离内匹配，防止路人抢锁。

## 5. 画面方向矫正与左右标定

### 5.0 画面摆正（解决物理安装侧装/歪斜/镜像）

摄像头支架物理安装可能存在 90°/180°/270° 侧装或任意小角度歪斜，歪斜过大会导致 YuNet 无法检出人脸。支持三种实时矫正并在 `/opt/aura_x5/config/face_follow.json` 中自动持久化（重启不丢失）：

- **一键自动摆正**：正对摄像头点击网页「一键自动摆正」（或 `POST /api/follow/command {"action": "auto_orient"}`），系统对原始画面分别尝试 `0°/90°/180°/270°` 选出置信度最高的方向，并利用 YuNet 双眼关键点倾角自动计算并拉平倾斜角度（`tilt_deg`）。
- **手动粗旋转 + 倾斜微调 + 镜像**：网页可直接选择 `0°/90°/180°/270°`，拖动 `-45° ~ +45°` 细角度滑块，或切换「水平镜像」，接口为 `POST /api/follow/command {"action": "set_orientation", "rotate": 90, "tilt_deg": -8.5, "flip_h": false}`。

### 5.1 左右方向标定

台架实测证据（人脸在画面左侧，cx ≈ 97）：

- 角度持续**减小**时，cx 从 100 收敛到 138（向画面中心 160 靠拢），步进随偏差减小自动收敛。
- 角度持续**增大**时，cx 从 97 降到 65（越转越偏）。

因此「人脸偏左 → 角度减小」成立，对称推出「人脸偏右 → 角度增大」，即 `invert=False`。

> 早期版本存在符号缺陷：步进取了偏差绝对值，导致人脸偏右时也在减小角度，
> 10 分钟实测中角度从 82° 一路冲到下限 30°。已修复为带符号步进，并补充了
> 「左右方向相反」「锁定确认前不发命令」等回归测试。

**更换摄像头安装方向或镜像后需重新标定**：在网页上切换「方向反转」，或点击「自动标定方向」，结果会自动持久化保存。

### 5.2 自动方向标定（推荐）

网页「自动标定方向」按钮，或 `POST /api/follow/command {"action": "calibrate_direction"}`。

流程（`firmware/face_follow/calibration.py`）：

1. 切到手动模式，舵机回中，等待人脸锁定（连续 3 次检测）。
2. 采样 4 帧人脸中心 `cx_a`。
3. 舵机转动 +6°，等待 1.6 s 稳定。
4. 再采样 4 帧 `cx_b`，舵机回中。
5. `slope = (cx_b - cx_a) / 6°`，`invert = slope > 0`，写回控制器配置。

用用户自己的脸作为参考物，不依赖场景纹理，也不需要舵机位置反馈。
标定失败（画面无人脸、转动后丢失目标）会给出明确原因，不修改现有配置。

> 标定需要人正对摄像头并保持不动约 5 秒。

## 6. 舵机所有权

物理 32 号引脚归舵机（`turntable_controller.PWM_BOARD_PIN = 32`，50 Hz）。

- 自动跟随、手动控制、agent 动作全部经过 `ServoController`，不允许多个模块直接触碰 PWM。
- 自动跟随期间，手动命令返回 409；agent 动作被拒绝。
- 隐私模式（转开 145°）和安全 kill switch 可打断自动跟随。
- 风扇 PWM 已从 32 号引脚移除：`hal_devices.PrivacyAndControls.PIN_FAN_PWM = None`，
  需要时用环境变量 `AURA_FAN_PWM_PIN` 指定其他引脚，且禁止填 32。

## 7. 网页控制台

集成在现有 AURA-X5 服务（端口 18080），不是独立页面：

```
http://<RDK_IP>:18080/face_follow.html
```

- 实时画面：MJPEG，带人脸框、中心参考线、锁定目标中心点与连线
- 控制信息：人脸中心坐标、偏差、舵机目标角度、控制状态、帧率、视频延迟、目标是否丢失
- 操作：自动跟随开关、停止跟随、手动控制（左/右/回中/角度/停止 PWM）、舵机回正、灵敏度/死区/步进调节、一键自动摆正、粗旋转（0/90/180/270°）、细角度倾斜微调（-45°~+45°）、水平镜像、自动方向标定、方向反转、重置锁定

接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/follow/status` | 完整遥测 JSON |
| GET | `/follow/stream` | MJPEG 标注流 |
| GET | `/follow/snapshot.jpg` | 单帧标注图 |
| POST | `/api/follow/command` | `mode_auto` / `mode_manual` / `mode_idle` / `left` / `right` / `center` / `stop` / `angle` / `recenter` / `tune` / `reset_tracker` / `set_rotation` / `set_orientation` / `auto_orient` / `calibrate_direction` |

POST 需要同源（`Origin` + `Sec-Fetch-Site: same-origin`），请从 RDK 地址打开页面。

## 8. 部署与运行

```bash
bash scripts/deploy_face_follow.sh 192.168.18.219
```

`hdmi_server.py` 默认随主服务自动启动 `FaceFollowService`（设置 `AURA_ENABLE_FACE_FOLLOW=0` 可显式关闭）。所有画面矫正与标定参数自动持久化至 `/opt/aura_x5/config/face_follow.json`。

脚本会同步模块、页面、模型，运行板端逻辑测试，关闭独立的 `yb-cam.service`（释放串口），重启 `aura-x5-hdmi.service` 并验证接口。

依赖：`pyserial`、`opencv-python`（含 `cv2.FaceDetectorYN`）、`numpy`。
模型：`/opt/aura_x5/models/face_detection_yunet_2023mar.onnx`（缺失时自动降级 Haar）。

测试：

```bash
python3 firmware/tests/test_follow_logic.py   # 逻辑与图像矫正测试（含 34 项校验）
```

## 9. 已知限制

- 4.7 fps 受 UART 带宽限制（460800 ≈ 46 KB/s 理论上限），已接近饱和。
- YuNet 对正脸和轻度侧脸有效，大幅低头/转头时会丢失。
- 舵机无位置反馈，角度是命令值；真实机械角度只能通过画面偏差间接确认。
- 丢失目标期间保持姿态，长时间丢失才缓慢回中。
