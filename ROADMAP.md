# AURA-X5 Project Roadmap (Robotics Dream Keeper Challenge — 2026 Winter)

- **Original Plan Deadline:** December 15, 2026 *(original schedule baseline)*
- **Actual Stage 3 Final Submission:** December 28, 2026 (`23:57:25 UTC+8`) — Official Showcase PR [#61](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61) (`open`, `Stage completed: 3`)
- **Judging:** December 16–31, 2026 · **Show & Tell / Awards:** January 7, 2027
- **Discord Thread (Final Check-In Posted):** https://discord.com/channels/1300358874280230994/1569684675004334110
- This document tracks original Stage 1–3 milestones alongside verified completion status and remaining future work.

---

## Milestone Overview

| Phase | Original Plan Window | Milestone Goal | Status |
|---|---|---|---|
| **Pre-Work (M0–M2)** | Nov 13 – Nov 22, 2026 | Host observer validation (12 FPS 20-min 0% drop), 640-tile OCR probe, EVT-B KiCad PCB (DRC=0), CadQuery 3D enclosure, RDK X5 `hbm_runtime` BPU bring-up, V2 HDMI 60 FPS UI | **Completed** |
| **Stage 1 — Ignite** | Nov 23 – Nov 24, 2026 | Capture & organize Stage 1 bring-up evidence (RDK Studio + SSH, ES8326 I2S Mic + buses, YOLO11n BPU detection), publish personal GitHub repo & Showcase PR | **Completed (2026-11-24)** |
| **Stage 2 — Build** | Nov 23 – Nov 26, 2026 | Finalize `PROPOSAL.md`, `ARCHITECTURE.md` (with ROS 2 node graph & compute plan), `ENGINEERING_PLAN.md` (BOM + Top-5 risks), update Discord & Showcase PR #15 | **Submitted (PR #15)** |
| **Stage 3A — Integration** | Nov 27 – Dec 05, 2026 *(original plan)* | Deploy & verify `aura_x5_ros` 4-node / 12-topic ROS 2 Humble bring-up on RDK X5, continuous BPU inference + `aura-x5-hdmi.service` 7" companion kiosk, 3D gesture, voice I/O, closed-loop face follow, and native Desktop Console encrypted sync | **Completed (2026-12-28; discrete EC11/Kill-Switch/DPDT HIL deferred to Future Work)** |
| **Stage 3B — Benchmarking** | Dec 06 – Dec 10, 2026 *(original plan)* | Run ≥35 s continuous concurrent BPU benchmarks (`benchmark_bpu_concurrent.py`) for YOLO11n (`51.12 FPS`) and MobileNetV2 (`471.73 FPS`) and commit raw JSON + Markdown metrics | **Completed (2026-12-10; `physical_test_plan.csv` 8-step HIL remains `NOT_RUN`)** |
| **Stage 3C — Final Launch** | Dec 11 – Dec 15, 2026 *(original plan)* | Publish Stage 3 1080p demo video (`stage3-demo`: `AURA-X5_Stage3_Fast.mp4`, `3 min 06 s`, plus `v3.0-stage3` extended & uncut live demo), submit Official Stage 3 Showcase PR #61, complete Discord final check-in | **Submitted (2026-12-28, PR #61)** |

---

## Detailed Task Board (Evidence-Backed Status)

### Stage 1–2 Completed Sprint (Nov 23 – Nov 26, 2026)
- [x] Verify RDK X5 SSH connectivity and `hbm_runtime 1.24.5` BPU execution (`scripts/test_bpu_on_rdk.py`)
- [x] Validate 40-pin GPIO zero-conflict hardware contract (`interfaces.json`)
- [x] Complete KiCad 9.0.7 PCB layout with 0 DRC errors and export Gerber/BOM (`electronics/`)
- [x] Generate watertight CadQuery 3D enclosure STLs (`mechanical/fit_check.json`)
- [x] Build V2 offline 60 FPS HDMI Web UI and solderless wiring guide (`ui_web/index.html`, `docs/03_hdmi_solderless_guide.md`)
- [x] Author Stage 2 core documents (`PROPOSAL.md`, `ARCHITECTURE.md`, `ENGINEERING_PLAN.md`, `ROADMAP.md`)
- [x] Scaffold ROS 2 package `aura_x5_ros` with launch file and parameter config (`ros2_ws/src/aura_x5_ros/`)
- [x] Capture Stage 1 evidence images and logs under `docs/evidence/stage1/` (`01_flash_and_ssh.png`, `02a/02b` hardware photos, `02_sensor_mic_i2s.png`, `03_first_ai_yolo11_bpu.png`, `yolo11_bpu_run.log`)
- [x] Push public personal repository (`147qaz258-ead/AURA-X5`) and open Stage 2 Showcase PR #15
- [x] Post Stage 1 & Stage 2 evidence links in personal Discord challenge thread

### Stage 3 Completed & Verified Deliverables (Completed through 2026-12-28)
- [x] Install & run `ros2 launch aura_x5_ros aura_x5.launch.py` on live RDK X5; verify all 4 nodes & 12 `/aura/*` topics (`/aura/perception_result`, `/aura/bpu_metrics` `BPU_ONLINE`)
- [x] Run continuous BPU perception workloads (`yolo11n_detect_bayese_640x640_nv12` & `mobilenetv2_224x224_nv12` via `hbm_runtime` NV12) alongside `systemd` `aura-x5-hdmi.service`
- [x] Run `scripts/benchmark_bpu_concurrent.py --duration 35` on live RDK X5 and commit raw JSON (`docs/evidence/stage3/bpu_yolo_benchmark.json`, `bpu_benchmark.json`) + Markdown table (`docs/BENCHMARKS_AND_SAFETY.md`)
- [x] Integrate and verify dual-end live Stage 3 companion stack: 7" touch kiosk, SEN0202 3D air-gesture navigation, closed-loop UART camera face-following turntable, voice I/O, and native Desktop Console (`desktop-console/`) encrypted calendar sync
- [x] Publish Stage 3 1080p submission demo video (`stage3-demo`: `AURA-X5_Stage3_Fast.mp4`, `3 min 06 s`, `1080p`) plus extended showcase & uncut original-audio live hardware demo (`v3.0-stage3`)
- [x] Submit Official Stage 3 Showcase PR [#61](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61) (`2026-12-28 23:57:25 UTC+8`, `Stage completed: 3`) and complete final Discord thread check-in

### Remaining / Future Work (Not Yet Physically Verified — Intentionally Unchecked)
- [ ] Wire discrete physical EC11 encoder, hardware Kill-Switch (`GPIO Pin 7`), and DPDT privacy switch (`V_PRIVACY_3V3`) on live RDK X5 and log measured GPIO interrupt & `<50 ms` HID abort latency *(currently verified in firmware & unit tests only)*
- [ ] Execute all 8 hardware-in-the-loop test cases in `verification/physical_test_plan.csv` *(all 8 rows currently `NOT_RUN`)*
- [ ] Optimize secondary UI/telemetry concurrent polling loop from measured `2.60 Hz` (YOLO11n) / `0.20 Hz` (MobileNetV2) toward the `20 Hz` target
- [ ] Publish and archive public URLs for 9+ external community posts/videos per `docs/ADVOCATOR_CONTENT_PLAN.md` *(drafts prepared in `docs/advocator_posts/`, external published URLs pending)*
