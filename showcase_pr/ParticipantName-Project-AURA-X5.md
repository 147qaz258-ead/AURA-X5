# AURA-X5: Embodied Proactive Desktop AI Co-Pilot

- **Participant:** 147qaz258-ead
- **Stage completed:** Stage 1 — Ignite; Stage 2 — Build; Stage 3 — Launch (`3`)
- **Official Showcase PR:** https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61 (`Submitted 2026-12-28 23:57:25 UTC+8`, Status: `open`)
- **Repository:** https://github.com/147qaz258-ead/AURA-X5
- **Demo video (Official PR Submission — `stage3-demo`):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/stage3-demo (`AURA-X5_Stage3_Fast.mp4`, `3 min 06 s`, `1080p`: https://github.com/147qaz258-ead/AURA-X5/releases/download/stage3-demo/AURA-X5_Stage3_Fast.mp4)
- **Extended Showcase & Uncut Live Hardware Demo (`v3.0-stage3`):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/v3.0-stage3 (`AURA-X5_Stage3_Demo_Video_1080p.mp4` & uncut original-audio `aura_x5_stage3_live_demo.mp4`)
- **Community post (Discord final check-in & thread):** https://discord.com/channels/1300358874280230994/1569684675004334110
- **License:** MIT

## Summary

AURA-X5 is a desktop embodied proactive AI co-pilot powered by the **D-Robotics RDK X5 (10 TOPS Bayes BPU)** paired with a **native Desktop Console (`desktop-console/`, Tauri 2 + Rust + React)**. Software-only desktop agents consume host GPU/CPU for vision, disrupt workflow with pop-ups, and inject simulated keystrokes without a physical emergency stop. AURA-X5 offloads continuous BPU visual inference, 7-inch touch interaction, 3D air-gesture navigation, closed-loop face-following turntable control, voice I/O, and safety gating onto an independent RDK X5 desktop companion terminal synced over encrypted LAN/USB-C with the host workstation. Stage 1 verified live RDK OS 3.5.0 SSH/RDK Studio bring-up, ES8326 I2S microphone capture, and on-device YOLO11n BPU detection; Stage 2 delivered the ROS 2 Humble package, DRC-clean custom KiCad HAT (`0` DRC errors), watertight 3D STLs, and solderless HDMI build path; Stage 3 completed live 4-node / 12-topic ROS 2 Humble bring-up, `systemd` 7-inch kiosk auto-start (`aura-x5-hdmi.service`), ≥35 s continuous concurrent BPU benchmarks (**YOLO11n 51.12 FPS / 15.48 ms avg / 23.76 ms P95 / 1,810 inferences over 35.41 s**; **MobileNetV2 471.73 FPS / 1.88 ms avg / 2.25 ms P95 / 16,553 inferences over 35.09 s**), dual-end desktop/board live demonstration, and Official Showcase PR #61 submission.

## Technical Highlights

- **RDK board / image:** D-Robotics RDK X5 8GB (`RDK OS 3.5.0`, `Ubuntu 22.04.5 LTS`, `Linux 6.1.83 aarch64`, TogetherROS / ROS 2 Humble), running auto-started `aura-x5-hdmi.service` (`http://0.0.0.0:18080`, `ws://0.0.0.0:8765`).
- **AI models and BPU runtime:** `hbm_runtime 1.24.5` (`HBRT 3.15.55.0`, `BPU Platform 1.3.6`) running continuous NV12 inference on the 10-TOPS Bayes BPU with strict fail-fast enforcement (zero silent CPU fallback):
  - `yolo11n_detect_bayese_640x640_nv12.bin`: **51.12 FPS**, **15.48 ms** avg, **23.76 ms** P95, `41.08 ms` max, **1,810** inferences over **35.41 s**, CPU `12.8%`, SoC `51.4 °C -> max 51.8 °C`, concurrent UI/telemetry loop measured **2.60 Hz** (`92` cycles vs `20 Hz` target).
  - `mobilenetv2_224x224_nv12.bin`: **471.73 FPS**, **1.88 ms** avg, **2.25 ms** P95, `22.46 ms` max, **16,553** inferences over **35.09 s**, CPU `17.7%`, SoC `49.8 °C -> max 52.1 °C`, concurrent UI/telemetry loop measured **0.20 Hz** (`7` cycles vs `20 Hz` target).
  - Closed-loop YuNet face tracking (`firmware/face_follow/`) driving an encoderless incremental servo turntable (`firmware/turntable_controller.py`).
- **Dual-end hardware, sensors & desktop console:** Live integrated Stage 3 hardware includes the 7-inch touch companion display, SEN0202 3D air-gesture navigation (`services/gesture/`), wired UART camera + motorized turntable, onboard voice I/O (`services/voice/`), and ES8326 I2S microphone (`plughw:1,0`), paired with the native PC Desktop Console (`desktop-console/`, unified timeline calendar, live face-lock & 3D telemetry dashboard, encrypted LAN sync). V1 HAT PCB (`electronics/`), EC11 rotary encoder, hardware Kill-Switch (`GPIO Pin 7`), DPDT privacy switch (`V_PRIVACY_3V3`), and USB-C OTG HID safety gate are implemented in firmware/hardware design and unit-tested (`verification/test_aura_x5.py`); full 8-step physical HIL verification (`verification/physical_test_plan.csv`) remains open as future work.
- **ROS 2 live verification:** `ros2 launch aura_x5_ros aura_x5.launch.py` verified on RDK X5 launching **4 / 4 nodes** (`/aura_sensor_node`, `/aura_bpu_perception_node`, `/aura_safety_gate_node`, `/aura_actuator_ui_bridge_node`) publishing **12 active `/aura/*` topics** (`ros2 topic echo --once /aura/bpu_metrics` confirmed `"bpu_ready": true, "status": "BPU_ONLINE"`), plus `/aura/reset_kill_latch` recovery service.
- **Pre-build & hardware baselines:** Host `12.00 FPS` / `0.00%` drop 20-minute screen capture (`14,394` frames), 90-line controlled 4K OCR tiling study (`26%` whole-screen → `77%–79%` `640×640` tiled), KiCad 9.0.7 custom HAT PCB (`32` parts, `36` nets, **0 DRC errors**), and `3/3` watertight CadQuery STLs (`mechanical/fit_check.json`).

## Architecture

```mermaid
flowchart LR
  PC["Native Desktop Console\n(desktop-console/: Unified Calendar,\nLive Vision & Encrypted Sync)"] <-->|"Encrypted LAN / USB-C WS :8765"| UI["/aura_actuator_ui_bridge_node\n(7in Kiosk UI + Turntable + USB HID)"]
  UI -->|"/aura/desktop_frame"| BPU["/aura_bpu_perception_node\n(10 TOPS Bayes BPU hbm_runtime +\nFace-Follow Visual Loop)"]
  SENS["/aura_sensor_node\n(3D Gesture + Voice + I2S Mic +\nRadar / Safety Inputs)"] -->|"/aura/radar_presence & /aura/kill_switch"| GATE["/aura_safety_gate_node\n(Physical-Only Approval Gate)"]
  BPU -->|"/aura/perception_result"| GATE
  GATE -->|"Physical Approval Only: /aura/hid_command"| UI
  UI -->|"Hardware USB-C HID (/dev/hidg0)"| PC
```

Full module responsibilities, failure modes, compute allocation, and ROS 2 topic/service rates are documented in [docs/ARCHITECTURE.md](https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ARCHITECTURE.md) and [docs/AURA_CORE_INTERACTION_SPEC.md](https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/AURA_CORE_INTERACTION_SPEC.md).

## Links and Evidence

### Stage 3 — Launch Evidence & Official Submission (2026-12-28)
- Official Showcase PR #61: https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61
- Official PR Submission Video Release (`stage3-demo`, `AURA-X5_Stage3_Fast.mp4`, `3 min 06 s`, `1080p`): https://github.com/147qaz258-ead/AURA-X5/releases/tag/stage3-demo
- Extended Showcase & Uncut Live Hardware Release (`v3.0-stage3`): https://github.com/147qaz258-ead/AURA-X5/releases/tag/v3.0-stage3
- Stage 3 Evidence Index & Live Keyframes: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/README.md
- Stage 3 Benchmarks, Calibration & Safety Manual: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/BENCHMARKS_AND_SAFETY.md
- Raw BPU YOLO11n Benchmark JSON (`51.12 FPS`, `35.41 s`, `1,810` inferences): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/bpu_yolo_benchmark.json
- Raw BPU MobileNetV2 Benchmark JSON (`471.73 FPS`, `35.09 s`, `16,553` inferences): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/bpu_benchmark.json
- Native Desktop Console (`desktop-console/`): https://github.com/147qaz258-ead/AURA-X5/tree/main/desktop-console
- Closed-Loop Face Follow Documentation & Firmware: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/FACE_FOLLOW.md
- Discord Final Check-In & Thread: https://discord.com/channels/1300358874280230994/1569684675004334110

### Stage 1 — Ignite Evidence (Verified on Live RDK X5, 2026-11-24)
- Stage 1 full report: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/STAGE1_IGNITE.md
- Flash + RDK Studio + SSH & internet screenshot: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/01_flash_and_ssh.png
- Live RDK X5 powered hardware & 40-pin wiring photo: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/02a_rdk_x5_hardware_bringup.jpg
- Live 3D-printed embodied dual-eye robot head prototype photo (RDK X5 + dual ESP32 + Arduino Uno): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/02b_embodied_dual_eye_prototype.jpg
- Sensor / ES8326 I2S microphone waveform & hardware interfaces: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/02_sensor_mic_i2s.png
- On-device YOLO11n BPU object detection output & runtime log: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/03_first_ai_yolo11_bpu.png
- Raw BPU runtime log: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage1/yolo11_bpu_run.log

### Stage 2 — Build Deliverables
- Stage 2 Proposal (concept, users, innovation, measurable targets): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/PROPOSAL.md
- Stage 2 Architecture (data-flow, modules, compute plan, ROS 2 graph): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ARCHITECTURE.md
- Stage 2 Engineering Plan (full BOM, schedule, top-5 risks, repo layout): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ENGINEERING_PLAN.md
- Public Project Roadmap: https://github.com/147qaz258-ead/AURA-X5/blob/main/ROADMAP.md
- ROS 2 Package (`aura_x5_ros` + launch + params): https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros
- Custom KiCad PCB (0 DRC errors, Gerber & BOM) + Watertight 3D STLs: https://github.com/147qaz258-ead/AURA-X5/tree/main/electronics

## Known Limitations and Safety

- **Concurrent Workload Rate Limitation:** During the 35 s concurrent BPU stress runs (`scripts/benchmark_bpu_concurrent.py`), the secondary UI state render + hardware telemetry poll loop achieved **2.60 Hz** (`92` cycles) alongside YOLO11n and **0.20 Hz** (`7` cycles) alongside MobileNetV2, which is below the script's `20 Hz` target due to synchronous polling/rendering overhead on the shared loop. Decoupling telemetry I/O into an asynchronous worker remains a planned optimization.
- **Unverified Physical HIL Scope (Honest Disclosure):** While the safety gate (`SafetyGatedAgentCore`), physical-only approval enforcement, Kill-Switch all-zero HID release packet (`0x00 * 8`), and 40-pin GPIO contract are implemented and verified in automated unit tests (`verification/test_aura_x5.py`), the 8-step physical HAT/HIL checklist (`verification/physical_test_plan.csv`)—including discrete physical EC11 encoder, hardware Kill-Switch GPIO Pin 7 interrupt latency measurement (`<50 ms`), and DPDT privacy rail bench measurements—remains `NOT_RUN` and is tracked as Remaining/Future Work in `ROADMAP.md`.
- **Actuator Safety & Privacy Architecture:** `SafetyGatedAgentCore.approve_current()` rejects any remote/software approval source (`PermissionError`), Kill-Switch latching immediately aborts queued macros and emits an all-zero HID release packet, and the V1/V2 DPDT hardware privacy switch architecture physically severs `V_PRIVACY_3V3` independently of software state.

---

I agree that this showcase document may be used by the Robotics Dream Keeper Challenge organizers for program promotion, judging, and archives as described in the official README.
