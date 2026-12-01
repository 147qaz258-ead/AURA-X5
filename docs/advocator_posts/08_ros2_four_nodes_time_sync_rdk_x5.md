# 从裸脚本到机器人总线：在 D-Robotics RDK X5 上构建 ROS 2 四节点架构、多传感器时间同步与 Fail-Fast 基线

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 机器人系统架构实战（第 8 篇）。  
> - 官方赛事仓库：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - RDK Course Demos：[https://github.com/D-Robotics/rdk-course-demos](https://github.com/D-Robotics/rdk-course-demos)  
> - AURA-X5 ROS 2 功能包源码：[https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros](https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros)

---

## 一、为什么要把桌面 AI 硬件也拆成标准 ROS 2 架构？

早期原型里，我们用单个 Python 进程（`websockets` + GPIO 轮询 + BPU 单次调用）快速打通了交互，但很快发现单进程脚本在真实机器上存在三个硬伤：
- 屏幕刷帧、传感器串口读数和 BPU 推理抢同一个线程，一个阻塞全部卡顿；
- 无法用 `ros2 topic hz`、`rqt_graph` 直接观测各子系统实时频率与延迟；
- 缺少统一的参数文件与故障恢复服务。

因此在 `aura_x5/ros2_ws/src/aura_x5_ros/` 中，我们严格按照 **TogetherROS / ROS 2 Humble** 规范重构了整套板端软件，形成四个职责单一、边界清晰的节点，通过 `aura_x5.launch.py` 与 `config/aura_x5_params.yaml` 一键拉起。

---

## 二、四节点数据流与 Topic/Service 契约设计

```text
[/aura_sensor_node: GPIO / UART Radar / I2C]
   ├── /aura/hardware_telemetry (2 Hz) ──────────► [/aura_actuator_ui_bridge_node]
   ├── /aura/privacy_state (2 Hz + edge) ────────► [/aura_actuator_ui_bridge_node]
   ├── /aura/radar_presence (5 Hz) ──────────────► [/aura_safety_gate_node]
   ├── /aura/kill_switch (20 Hz + edge) ─────────► [/aura_safety_gate_node]
   └── /aura/physical_input (event) ─────────────► [/aura_safety_gate_node]

[/aura_actuator_ui_bridge_node: USB-C HID + HDMI/SPI UI]
   ├── /aura/desktop_frame (1-5 Hz) ─────────────► [/aura_bpu_perception_node]
   └── /aura/action_proposal & /aura/physical_input ► [/aura_safety_gate_node]

[/aura_bpu_perception_node: 10 TOPS hbm_runtime]
   ├── /aura/perception_result (15 Hz) ──────────► [/aura_safety_gate_node]
   └── /aura/bpu_metrics (2 Hz) ─────────────────► [/aura_actuator_ui_bridge_node]

[/aura_safety_gate_node: SafetyGatedAgentCore]
   ├── /aura/hid_command (gated) ────────────────► [/aura_actuator_ui_bridge_node]
   └── /aura/ui_state (5 Hz) ────────────────────► [/aura_actuator_ui_bridge_node]
```

### 1. `/aura_sensor_node`（高频物理安全 + 真实传感，绝不造假）
- **20 Hz 急停与旋钮监测**：读取 `Pin 7` Kill-Switch 与 `Pin 16` EC11 按键下降沿，一旦按下立刻广播 `/aura/kill_switch` (`Bool`)；
- **5 Hz HLK-LD2410C 毫米波雷达**：解析 `256000 baud` `/dev/ttyS1` 上的 23 字节协议帧（帧头 `F4 F3 F2 F1`，帧尾 `F8 F7 F6 F5`），提取人体移动距离与静止距离；
- **2 Hz I2C-5 遥测**：对 SHT40（`0x44`）强制执行 **Sensirion CRC-8 (`poly=0x31, init=0xFF`)** 校验，并采集 INA219（`0x40`）总线电压；**传感器未连接时显式报 `connected=false`，绝不编造假数值**。

### 2. `/aura_bpu_perception_node`（15 Hz 持续 BPU 推理 + 零 CPU 降级）
- 启动时加载编译后的 `.bin`/`.hbm` 模型至 RDK X5 Bayes BPU；若缺少 `hbm_runtime` 或模型文件，显式抛出 `BPUUnavailableError` 并发布 `status="BPU_UNAVAILABLE"`，**绝不静默切换 CPU 冒充 BPU**；
- 持续计算近 100 帧推理延迟的平均值与 P95、实测 FPS，并读取 `/sys/class/thermal/thermal_zone*/temp` 发布 SoC 板温到 `/aura/bpu_metrics`。

### 3. `/aura_safety_gate_node`（多源融合、超时淘汰与复位服务）
- 所有跨节点消息均携带单调纳秒时间戳 `ts_ns = self.get_clock().now().nanoseconds`；
- 通过 `contracts.py` 中的 `evaluate_sensor_sync()` 校验视觉与雷达传感器的时间对齐度（默认最大允许偏差 `max_sync_skew_ms: 500.0 ms`）；
- 待审批提案超过 `proposal_ttl_sec: 120.0 s` 自动过期淘汰，防止用户误触批准几分钟前的旧建议；
- 提供 `/aura/reset_kill_latch`（`std_srvs/srv/Trigger`）标准服务，支撑受控故障恢复。

### 4. `/aura_actuator_ui_bridge_node`（端边 WS 桥接 + 60 FPS UI + HID 执行）
- 在板端同时拉起本地 HTTP (`8080`) 与 WebSocket (`8765`) 服务，既能对接宿主机 `pc_live_agent.py`，又能驱动本地 60 FPS HDMI Kiosk UI，并在退出清理钩子中强制执行 `_write_hid_release()`。

---

## 三、工程化细节：让 ROS 2 逻辑能在 PC 端无板单元测试

一个常见工程痛点是：`rclpy` 只在 RDK X5 ARM64 Ubuntu 环境存在，平时在 Windows 笔记本改代码没法跑测试。我们把所有 Topic 常量、JSON 编解码、传感器时间同步判定 `evaluate_sensor_sync()` 和安全门控核心抽离为**零 `rclpy` 依赖的纯 Python 模块**（`contracts.py` + `firmware/agent_core.py`）。

结果就是：我们在开发机上不插开发板就能随时跑完 `verification/test_aura_x5.py` 全套单元测试，提前拦截接口漂移与安全逻辑回归，上板后即可一次 `colcon build` 编译拉起。

- **官方赛事仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)
- **AURA-X5 ROS 2 包**：[https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros](https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros)

#D-Robotics #RDKChallenge #RDKX5 #ROS2 #TogetherROS #机器人架构 #EdgeAI
