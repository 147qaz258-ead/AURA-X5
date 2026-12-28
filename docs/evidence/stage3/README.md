# Stage 3 Evidence Package — AURA-X5 (RDK X5 + Desktop Console)

This directory contains verified **Stage 3 — Launch** submission references, live hardware demonstration recordings, keyframe captures, and continuous BPU concurrent benchmark logs collected directly from the live **D-Robotics RDK X5 (8GB / 10 TOPS BPU)** paired with the **AURA Desktop Console** (`desktop-console/`).

---

## 0. Official Submission & Release Map (Avoiding Release Confusion)

- **Official Showcase PR #61:** https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61 (`Stage completed: 3` · Submitted `2026-12-28 23:57:25 UTC+8` · Status: `open`)
- **Discord Final Check-In & Thread:** https://discord.com/channels/1300358874280230994/1569684675004334110

This repository hosts **two distinct Stage 3 video releases** for clarity:

| Release Tag | Role | Included Video Assets | Link |
|---|---|---|---|
| **`stage3-demo`** | **Official PR #61 Submission Video** | `AURA-X5_Stage3_Fast.mp4` (`3 min 06 s`, `1080p`) — the exact video referenced by Official Showcase PR #61 | https://github.com/147qaz258-ead/AURA-X5/releases/tag/stage3-demo |
| **`v3.0-stage3`** | **Extended Showcase & Uncut Live Hardware Archive** | `AURA-X5_Stage3_Demo_Video_1080p.mp4` (`03:05`, 1080p full narrated showcase) + `aura_x5_stage3_live_demo.mp4` (`01:59`, 720p uncut original-audio live hardware interaction) | https://github.com/147qaz258-ead/AURA-X5/releases/tag/v3.0-stage3 |

---

## 1. Stage 3 Showcase & Live Hardware Videos

| Video | Format & Audio | Direct Release Link | In-Repo Copy |
|---|---|---|---|
| **Official PR #61 Submission Video (`3 min 06 s`, `stage3-demo`)** | `1080p` Stage 3 submission cut referenced directly in Showcase PR #61 | [`AURA-X5_Stage3_Fast.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/stage3-demo/AURA-X5_Stage3_Fast.mp4) | Hosted in `stage3-demo` release |
| **Extended Stage 3 Showcase (`03:05`, `v3.0-stage3`)** | Complete overview: cold boot auto-kiosk, 7" touch + 3D air-gesture, offline cache, PC × RDK X5 proactive approval, face tracking & benchmarks (Chinese narration + subtitles) | [`AURA-X5_Stage3_Demo_Video_1080p.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/AURA-X5_Stage3_Demo_Video_1080p.mp4) | [`aura_x5_stage3_showcase.mp4` (720p, 35.1 MB)](./aura_x5_stage3_showcase.mp4) |
| **Uncut One-Take Live Hardware Demo (`01:59`, `v3.0-stage3`)** | 100% authentic one-take live interaction preserving both operator voice & AURA-X5 onboard voice synthesis (denoised + `-16 LUFS` normalized, zero cuts) | [`aura_x5_stage3_live_demo.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/aura_x5_stage3_live_demo.mp4) | [`aura_x5_stage3_live_demo.mp4` (720p, 38.6 MB)](./aura_x5_stage3_live_demo.mp4) |

- **Preview animation:** [`stage3_live_preview.gif`](./stage3_live_preview.gif)

### Uncut Live Demo Timeline (`aura_x5_stage3_live_demo.mp4`)

| Timestamp | Demonstrated Capability | Real Hardware & Software Involved |
|---|---|---|
| `00:00 – 00:39` | **Proactive Card & Voice Self-Check → One-Tap Approval** | RDK X5 7" companion kiosk displays live telemetry (`SoC 47.4°C`, turntable `83°`, safety latch clear) and proactive schedule card; operator approves directly on the console |
| `00:39 – 01:16` | **Real-Time Face Tracking, 3D Spatial Telemetry & Voice Feedback** | Desktop Console (`LiveVision` + 3D spatial console) streams live `FACE LOCK` tracking, servo angle feedback, SoC/BPU load telemetry, while the 7" companion responds with real-time voice report |
| `01:16 – 01:59` | **Encrypted Bidirectional Calendar Synchronization** | Unified Timeline Calendar on PC (`AURA-X5 已连接`, live SoC temperature) stays strictly synchronized with the RDK X5 7" companion calendar with full source evidence drill-down |

---

## 2. Live Keyframe Captures

| 01 · Proactive Companion Card & Telemetry | 02 · Live Face Lock & 3D Telemetry Console | 03 · Bidirectional Timeline Calendar Sync |
|---|---|---|
| ![Proactive Card](./01_live_proactive_approval.jpg) | ![Face Follow & 3D Console](./02_live_face_follow_3d.jpg) | ![Dual Calendar Sync](./03_live_dual_calendar_sync.jpg) |

---

## 3. Continuous Concurrent BPU Benchmark Logs (≥35 s On-Board)

| Model (`hbm_runtime 1.24.5`) | Input Shape | Avg / P95 Latency | Throughput & Count | Concurrent Loop (20 Hz target) | Peak SoC Temp | Raw JSON Evidence |
|---|---|---|---|---|---|---|
| `yolo11n_detect_bayese_640x640_nv12` | `1×3×640×640` NV12 | **15.48 ms** / **23.76 ms** | **51.12 FPS** (`1,810` inferences / `35.41 s`) | **2.60 Hz** (`92` cycles; below `20 Hz` target) | `51.8 °C` | [`bpu_yolo_benchmark.json`](./bpu_yolo_benchmark.json) |
| `mobilenetv2_224x224_nv12` | `1×3×224×224` NV12 | **1.88 ms** / **2.25 ms** | **471.73 FPS** (`16,553` inferences / `35.09 s`) | **0.20 Hz** (`7` cycles; below `20 Hz` target) | `52.1 °C` | [`bpu_benchmark.json`](./bpu_benchmark.json) |

Full methodology, ROS 2 Humble 4-node / 12-topic verification, calibration steps, and physical safety guardrails are documented in [`docs/BENCHMARKS_AND_SAFETY.md`](../../BENCHMARKS_AND_SAFETY.md).
