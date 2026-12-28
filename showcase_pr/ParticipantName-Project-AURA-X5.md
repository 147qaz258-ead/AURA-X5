# AURA-X5: Embodied Proactive Desktop AI Co-Pilot

- **Participant:** 147qaz258-ead
- **Stage completed:** Stage 1 — Ignite; Stage 2 — Build; Stage 3 — Launch (`3`)
- **Repository:** https://github.com/147qaz258-ead/AURA-X5
- **Demo video (Full Stage 3 Showcase, 1080p, 03:05):** https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/AURA-X5_Stage3_Demo_Video_1080p.mp4 (in-repo 720p: `docs/evidence/stage3/aura_x5_stage3_showcase.mp4`)
- **Live Uncut Hardware Demo (Original Voice + Device Audio, 01:59):** https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/aura_x5_stage3_live_demo.mp4 (in-repo: `docs/evidence/stage3/aura_x5_stage3_live_demo.mp4`)
- **Community post:** https://discord.com/channels/1300358874280230994/1569684675004334110
- **License:** MIT

## Summary

AURA-X5 is a dual-end **desktop embodied proactive AI co-pilot platform** built on the **D-Robotics RDK X5 (8GB / 10 TOPS Bayes BPU)** paired with a **native Desktop Console (`desktop-console/`, Tauri 2 + Rust + React)**. Software-only desktop agents drain host compute with continuous vision loops, disrupt focus with intrusive pop-ups, and inject simulated input without physical safety guarantees. AURA-X5 moves real-time perception, multi-sensor interaction (7-inch touch display, SEN0202 3D air-gesture control, closed-loop visual face-following motorized turntable, and onboard voice I/O), and physical safety gating onto an independent RDK X5 desktop companion terminal. On the board, a 4-node ROS 2 Humble graph (`aura_x5_ros`) coordinates continuous `hbm_runtime` BPU inference, sensor telemetry, and a non-bypassable safety gate while serving an auto-started 60 FPS 7-inch kiosk UI (`aura-x5-hdmi.service`). On the PC, the native Desktop Console provides a local-first SQLCipher unified timeline calendar, live vision & 3D spatial telemetry inspection, encrypted LAN auto-discovery/sync, and full evidence drill-down. Stage 3 delivers live dual-end end-to-end operation, verified ≥35 s continuous concurrent BPU benchmarks (**YOLO11n 51.12 FPS / 15.48 ms / 51.8°C** and **MobileNetV2 471.73 FPS / 1.88 ms / 52.1°C**), closed-loop face tracking, and an uncut original-audio live demonstration.

## Technical Highlights

- **RDK board / image:** D-Robotics RDK X5 8GB (`RDK OS 3.5.0`, `Ubuntu 22.04.5 LTS`, `Linux 6.1.83 aarch64`, TogetherROS / ROS 2 Humble), running `aura-x5-hdmi.service` auto-kiosk on boot.
- **AI models and BPU runtime:** `hbm_runtime 1.24.5` (`HBRT 3.15.55.0`, `BPU Platform 1.3.6`) running continuous concurrent workloads on the 10-TOPS Bayes BPU with strict fail-fast enforcement (zero silent CPU fallback):
  - `yolo11n_detect_bayese_640x640_nv12.bin`: **51.12 FPS** (`1,810` frames / `35.41 s`), Avg **15.48 ms**, P95 `23.76 ms`, CPU `12.8%`, max SoC temp **`51.8 °C`** (`docs/evidence/stage3/bpu_yolo_benchmark.json`).
  - `mobilenetv2_224x224_nv12.bin`: **471.73 FPS** (`16,553` frames / `35.09 s`), Avg **1.88 ms**, P95 `2.25 ms`, CPU `17.7%`, max SoC temp **`52.1 °C`** (`docs/evidence/stage3/bpu_benchmark.json`).
  - Real-time YuNet closed-loop visual face tracking (`firmware/face_follow/`) driving an encoderless incremental servo turntable (`turntable_controller.py`).
- **Dual-end software stack (Edge + Native Desktop Console):** Full PC companion client in `desktop-console/` (Tauri 2 + Rust + React) synced over encrypted LAN with RDK X5 via unified contract (`contracts/aura-contract.json`), featuring unified timeline calendar, live face-lock & 3D spatial console (`LiveVision.tsx`, `AuraLiveDashboard.tsx`), and source evidence drill-down.
- **Multimodal sensors & embodied actuators:** 7-inch touch display, SEN0202 3D air-gesture navigation (`services/gesture/`), wired UART camera + motorized turntable (`firmware/face_follow/`), onboard voice I/O (`services/voice/`), ES8326 I2S mic, hardware Kill-Switch (`GPIO Pin 7`), DPDT hardware privacy power-cut (`V_PRIVACY_3V3`), and USB-C OTG Composite HID (`/dev/hidg0`/`/dev/hidg1`).
- **ROS 2 design:** Verified live 4-node ROS 2 Humble launch (`aura_x5_ros`: `/aura_sensor_node`, `/aura_bpu_perception_node`, `/aura_safety_gate_node`, `/aura_actuator_ui_bridge_node`) publishing 12 active `/aura/*` topics plus `/aura/reset_kill_latch` recovery service.
- **Open hardware & pre-build validation:** KiCad 9.0.7 custom HAT PCB (32 parts, 36 nets, **0 DRC errors**), **3/3 watertight** CadQuery STL enclosure parts, 20-minute `12.00 FPS` (`0.00%` drop) host capture baseline, and controlled 4K OCR tiling study (`640×640` tiling improving recognition from `26%` to `77%–79%`).

## Architecture

```mermaid
flowchart LR
  PC["Native Desktop Console\n(Tauri 2 + Rust + React:\nUnified Calendar / LiveVision / Sync)"] <-->|"Encrypted LAN / USB-C WS :8765"| UI["/aura_actuator_ui_bridge_node\n(7in Kiosk UI + Turntable + USB HID)"]
  UI -->|"/aura/desktop_frame"| BPU["/aura_bpu_perception_node\n(10 TOPS Bayes BPU hbm_runtime +\nFace-Follow Visual Loop)"]
  SENS["/aura_sensor_node\n(3D Gesture + Voice + Radar +\nKill-Switch + DPDT Privacy)"] -->|"/aura/radar_presence & /aura/kill_switch"| GATE["/aura_safety_gate_node\n(Physical-Only Approval Gate)"]
  BPU -->|"/aura/perception_result"| GATE
  GATE -->|"Physical Approval Only: /aura/hid_command"| UI
  UI -->|"Hardware USB-C HID (/dev/hidg0)"| PC
```

Full module responsibilities, failure modes, compute allocation, and ROS 2 topic/service rates are documented in [docs/ARCHITECTURE.md](https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ARCHITECTURE.md) and [docs/AURA_CORE_INTERACTION_SPEC.md](https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/AURA_CORE_INTERACTION_SPEC.md).

## Links and Evidence

### Stage 3 — Launch Evidence (Verified Live Dual-End System, 2026-12-28)
- Stage 3 Evidence Index & Timeline: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/README.md
- Uncut Live Hardware + Original Audio Demo Video (`720p`, `01:59`): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/aura_x5_stage3_live_demo.mp4
- Live Demo Animated Preview GIF: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/stage3_live_preview.gif
- Live Keyframe — 7" Proactive Approval & Telemetry: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/01_live_proactive_approval.jpg
- Live Keyframe — PC Console Real-Time Face Lock & 3D Spatial View: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/02_live_face_follow_3d.jpg
- Live Keyframe — PC ↔ RDK X5 Bidirectional Calendar Sync: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/03_live_dual_calendar_sync.jpg
- Continuous BPU Concurrent Benchmark (`YOLO11n` 51.12 FPS, 35.41 s): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/bpu_yolo_benchmark.json
- Continuous BPU Concurrent Benchmark (`MobileNetV2` 471.73 FPS, 35.09 s): https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/evidence/stage3/bpu_benchmark.json
- Stage 3 Benchmarks, Calibration & Safety Manual: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/BENCHMARKS_AND_SAFETY.md
- Native Desktop Console Source (`desktop-console/`): https://github.com/147qaz258-ead/AURA-X5/tree/main/desktop-console

### Stage 1 & Stage 2 — Ignite & Build Deliverables
- Stage 1 full report & live bring-up logs: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/STAGE1_IGNITE.md
- Stage 2 Proposal / Architecture / Engineering Plan: https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/PROPOSAL.md · https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ARCHITECTURE.md · https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/ENGINEERING_PLAN.md
- ROS 2 Package (`aura_x5_ros` + launch + params): https://github.com/147qaz258-ead/AURA-X5/tree/main/ros2_ws/src/aura_x5_ros
- Custom KiCad PCB (0 DRC errors, Gerber & BOM) + Watertight 3D STLs: https://github.com/147qaz258-ead/AURA-X5/tree/main/electronics

## Known Limitations and Safety

- **Actuator Safety:** Because AURA-X5 can inject real USB-C HID keyboard/mouse events via `/dev/hidg0`, all automated software/remote approval paths are rejected (`PermissionError`). Only explicit local physical confirmation triggers actuation, and pressing the hardware Kill-Switch (`GPIO Pin 7`) latches the safety gate, aborts all pending macros, and immediately writes an 8-byte all-zero HID release packet (`0x00 * 8`) to prevent stuck modifier keys.
- **Privacy Guarantee:** Flipping the front-panel DPDT switch physically disconnects the 3.3V supply (`V_PRIVACY_3V3`) to the microphone/camera rail independently of OS or software state; offline mode gracefully retains local cached schedules without stalling.
- **Known Limitations:** `hbm_runtime` executes exclusively on RDK X5 ARM64 Linux (host PC tests verify contracts/logic); dense 12px Chinese text on 4K displays requires `640×640` ROI tiling rather than single-frame downscaling; USB-C OTG gadget requires a data-capable cable (with automatic LAN WebSocket fallback).

---

I agree that this showcase document may be used by the Robotics Dream Keeper Challenge organizers for program promotion, judging, and archives as described in the official README.
