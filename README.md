# AURA-X5: Embodied Proactive Desktop AI Co-Pilot on D-Robotics RDK X5

> **Robotics Dream Keeper Challenge — 2026 Winter (Stage 1 + Stage 2 + Stage 3 Complete)**  
> **Dual-End Architecture:** **D-Robotics RDK X5 Edge Companion** (`firmware/` + `ros2_ws/` + `ui_web/` + `services/`) × **Native Desktop Console** (`desktop-console/`, Tauri 2 + Rust + React)  
> **Hardware Baseline:** D-Robotics RDK X5 (10 TOPS Bayes BPU + 8-Core Cortex-A55 + 7" Touch Display + Motorized Turntable + 3D Gesture + Voice + UART Camera)  
> **License:** MIT ([LICENSE](./LICENSE)) · **Unified Contracts:** [`interfaces.json`](./interfaces.json) & [`contracts/aura-contract.json`](./contracts/aura-contract.json)

AURA-X5 is a full-stack **desktop embodied proactive AI companion platform** combining an independent **D-Robotics RDK X5 edge terminal** with a **native Windows/Cross-platform Desktop Console (`desktop-console/`)**. Instead of interrupting your main monitor with intrusive pop-ups or draining host compute with continuous vision loops, AURA-X5 offloads edge perception, voice interaction, 3D gesture control, and closed-loop face-following turntable actuation to the RDK X5 (10-TOPS BPU + ROS 2 Humble), surfaces evidence-backed proactive cards on its 7-inch companion screen, and stays encrypted-synchronized with the PC unified timeline calendar under strict hardware safety and privacy guardrails.

---

## Stage 3 Official Submission & Demo Videos

- **Official Showcase PR #61:** https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/pull/61 (`Stage completed: 3` · Submitted `2026-12-28 23:57:25 UTC+8` · Status: `open`)
- **Discord Final Check-In & Thread:** https://discord.com/channels/1300358874280230994/1569684675004334110
- **Release Guide (Two Distinct Releases):**
  - **`stage3-demo` (Official PR Submission Video):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/stage3-demo — contains [`AURA-X5_Stage3_Fast.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/stage3-demo/AURA-X5_Stage3_Fast.mp4) (`3 min 06 s`, `1080p`), referenced directly by Showcase PR #61.
  - **`v3.0-stage3` (Extended Showcase & Uncut Live Hardware Demo):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/v3.0-stage3 — contains the full narrated showcase (`AURA-X5_Stage3_Demo_Video_1080p.mp4`) and the uncut original-audio live hardware recording (`aura_x5_stage3_live_demo.mp4`).

Click either video cover below to watch/download from **`v3.0-stage3`**, or open the in-repo 720p copies in [`docs/evidence/stage3/`](./docs/evidence/stage3/):

| 🎬 Full Stage 3 Official Showcase Video (`03:05`, Narrated + Subtitles) | 🎥 Uncut One-Take Live Hardware Demo (`01:59`, Original Voice + Device Audio) |
|---|---|
| [![Watch Stage 3 Showcase Video](./docs/evidence/stage3/cover_showcase_video.jpg)](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/AURA-X5_Stage3_Demo_Video_1080p.mp4) | [![Watch Uncut Live Hardware Demo](./docs/evidence/stage3/cover_live_demo_video.jpg)](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/aura_x5_stage3_live_demo.mp4) |
| **1080p Full Release (`v3.0-stage3`):** [`AURA-X5_Stage3_Demo_Video_1080p.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/AURA-X5_Stage3_Demo_Video_1080p.mp4) · **In-Repo 720p:** [`aura_x5_stage3_showcase.mp4`](./docs/evidence/stage3/aura_x5_stage3_showcase.mp4) | **Direct Release (`v3.0-stage3`):** [`aura_x5_stage3_live_demo.mp4`](https://github.com/147qaz258-ead/AURA-X5/releases/download/v3.0-stage3/aura_x5_stage3_live_demo.mp4) · **In-Repo 720p:** [`aura_x5_stage3_live_demo.mp4`](./docs/evidence/stage3/aura_x5_stage3_live_demo.mp4) |

<p align="center">
  <img src="./docs/evidence/stage3/stage3_live_preview.gif" alt="AURA-X5 Stage 3 Live Hardware & Desktop Console Demo Preview" width="84%" />
</p>

- **Official PR Submission Release (`stage3-demo`):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/stage3-demo
- **Extended Showcase & Uncut Live Release (`v3.0-stage3`):** https://github.com/147qaz258-ead/AURA-X5/releases/tag/v3.0-stage3
- **Stage 3 Evidence Index & Timeline:** [`docs/evidence/stage3/README.md`](./docs/evidence/stage3/README.md)

| 01 · 7" Companion Proactive Card & Live Voice Telemetry | 02 · PC Console Real-Time Face Lock & 3D Spatial View | 03 · Encrypted PC ↔ RDK X5 Unified Calendar Sync |
|---|---|---|
| ![Proactive Card](./docs/evidence/stage3/01_live_proactive_approval.jpg) | ![Face Follow & 3D Console](./docs/evidence/stage3/02_live_face_follow_3d.jpg) | ![Dual Calendar Sync](./docs/evidence/stage3/03_live_dual_calendar_sync.jpg) |
| Live SoC `47.4°C`, turntable `83°`, safety latch clear, proactive reminder card with one-tap confirmation | `desktop-console` Live Vision (`FACE LOCK`), 3D turntable pose visualization, real-time BPU/core telemetry | PC unified timeline calendar (`AURA-X5 已连接`, live temp) synced in real time with the 7" companion display |

### Verified Stage 3 On-Board Benchmarks (`RDK X5`, `hbm_runtime 1.24.5`)

| Subsystem / Model | Measured Performance | Thermal / Stability | Raw Evidence |
|---|---|---|---|
| **BPU `yolo11n_detect_bayese_640x640_nv12`** | **51.12 FPS** · Avg **15.48 ms** / P95 `23.76 ms` | Continuous `35.41 s` dual-workload · Max **`51.8 °C`** | [`bpu_yolo_benchmark.json`](./docs/evidence/stage3/bpu_yolo_benchmark.json) |
| **BPU `mobilenetv2_224x224_nv12`** | **471.73 FPS** · Avg **1.88 ms** / P95 `2.25 ms` | Continuous `35.09 s` dual-workload · Max **`52.1 °C`** | [`bpu_benchmark.json`](./docs/evidence/stage3/bpu_benchmark.json) |
| **ROS 2 Humble Live Bring-Up** | **4 / 4 nodes**, **12 active `/aura/*` topics** | `aura-x5-hdmi.service` auto-start kiosk (`:18080` / `:8765`) | [`docs/BENCHMARKS_AND_SAFETY.md`](./docs/BENCHMARKS_AND_SAFETY.md) |
| **Host Capture & 4K Tiled OCR** | **12.00 FPS**, **0.00% drop** (`20 min`) · `640×640` tiling **26% → 79%** | Stop latency `26 ms`, `0` post-stop frames | [`docs/BENCHMARKS_AND_SAFETY.md`](./docs/BENCHMARKS_AND_SAFETY.md) |
| **Hardware Safety & PCB/CAD** | KiCad **0 DRC errors** · **3/3 watertight STLs** | Physical-only approval · **`<50 ms` Kill-Switch** · **DPDT privacy cut** | [`electronics/validation.json`](./electronics/validation.json) |

---

## Dual-End System Overview (RDK X5 Edge + Native Desktop Console)

| Layer | Repository Path | Core Responsibilities |
|---|---|---|
| **RDK X5 Edge Companion** | [`firmware/`](./firmware/), [`services/`](./services/), [`ui_web/`](./ui_web/), [`ros2_ws/`](./ros2_ws/) | 10-TOPS BPU vision (`hbm_runtime`), closed-loop YuNet face-following turntable (`firmware/face_follow/`), SEN0202 3D gesture navigation (`services/gesture/`), onboard voice I/O (`services/voice/`), 7" touch kiosk UI, ROS 2 4-node graph, hardware safety gate & USB-C HID |
| **Native Desktop Console (PC)** | [`desktop-console/`](./desktop-console/) | Tauri 2 + Rust + React desktop workstation app: Unified Timeline Calendar (SQLCipher local-first DB), real-time Live Vision & 3D telemetry dashboard (`LiveVision.tsx`, `AuraLiveDashboard.tsx`), 7" companion mirroring, encrypted LAN auto-discovery & sync, Obsidian/browser connectors, opportunity radar & source evidence drill-down |
| **Unified Protocol & UX Guardrails** | [`contracts/aura-contract.json`](./contracts/aura-contract.json), [`interfaces.json`](./interfaces.json), [`docs/AURA_CORE_INTERACTION_SPEC.md`](./docs/AURA_CORE_INTERACTION_SPEC.md) | Cross-language PC ↔ RDK X5 message contracts, 40-pin zero-conflict GPIO spec, L1/L2/L3 anti-drift interaction architecture |

---

## Why AURA-X5? (Beyond Stock Demos)

| Pain Point of Software-Only Desktop Agents | AURA-X5 Hardware + Edge-AI Solution |
|---|---|
| Continuous screen/camera perception drains PC GPU/CPU and raises privacy concerns | **10 TOPS BPU offloading** on RDK X5 (`hbm_runtime`) + **DPDT hardware privacy switch** physically severing `V_PRIVACY_3V3` to mic/camera |
| Pop-up notifications interrupt flow on the main monitor | **Dedicated 7" touch companion console** + **SEN0202 3D air-gesture navigation** + **motorized face-following turntable** |
| Software-simulated mouse/keyboard is fragile and lacks a physical e-stop | **USB-C OTG Composite Gadget** (`ecm.usb0` + `/dev/hidg0` + `/dev/hidg1`) gated by **physical approval** and **hardware Kill-Switch (<50 ms abort)** |
| Fragmented scripts vs. real daily desktop product | Complete **Tauri 2 + Rust Desktop Console** synced with **ROS 2 Humble** edge runtime over encrypted LAN/USB-C |

---

## Challenge Deliverables Navigation (Stages 1–3)

| Stage | Official Deliverable | Project File |
|---|---|---|
| **Stage 1 — Ignite** | Bring-up, SSH, Sensor/Peripheral Proof, First BPU AI Task | [`docs/STAGE1_IGNITE.md`](./docs/STAGE1_IGNITE.md) |
| **Stage 2 — Build** | Concept & Application Proposal | [`docs/PROPOSAL.md`](./docs/PROPOSAL.md) |
| **Stage 2 — Build** | System Architecture, Compute Plan & ROS 2 Node Graph | [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) |
| **Stage 2 — Build** | Engineering Plan (Full BOM, Schedule, Top-5 Risks, Repo Layout) | [`docs/ENGINEERING_PLAN.md`](./docs/ENGINEERING_PLAN.md) |
| **Stage 2 — Build** | Public Project Roadmap | [`ROADMAP.md`](./ROADMAP.md) |
| **Stage 3 — Launch** | Full-System Uncut Live Video (Original Audio), Keyframes & BPU JSONs | [`docs/evidence/stage3/README.md`](./docs/evidence/stage3/README.md) · [`aura_x5_stage3_live_demo.mp4`](./docs/evidence/stage3/aura_x5_stage3_live_demo.mp4) |
| **Stage 3 — Launch** | Native Desktop Console (Tauri 2 + Rust + React) & Unified Contract | [`desktop-console/`](./desktop-console/) · [`contracts/aura-contract.json`](./contracts/aura-contract.json) |
| **Stage 3 — Launch** | ROS 2 Package & Concurrent BPU Benchmark / Safety Manual | [`ros2_ws/src/aura_x5_ros/`](./ros2_ws/src/aura_x5_ros/) · [`docs/BENCHMARKS_AND_SAFETY.md`](./docs/BENCHMARKS_AND_SAFETY.md) |
| **Hardware (V1 & V2)** | Custom KiCad PCB (0 DRC errors), Gerber, 3D STEP/STL, Solderless HDMI Guide | [`electronics/`](./electronics/) · [`mechanical/`](./mechanical/) · [`docs/02_manufacturing_and_assembly.md`](./docs/02_manufacturing_and_assembly.md) · [`docs/03_hdmi_solderless_guide.md`](./docs/03_hdmi_solderless_guide.md) |
| **Showcase PR** | Official Winter Challenge PR Template (for `D-Robotics/Robotics-Dream-Keeper-Challenge-Winter`) | [`showcase_pr/ParticipantName-Project-AURA-X5.md`](./showcase_pr/ParticipantName-Project-AURA-X5.md) |
| **Camera Face Follow** | Closed-loop face following (UART camera → orientation correction → YuNet → incremental servo loop) | [`docs/FACE_FOLLOW.md`](./docs/FACE_FOLLOW.md) · [`firmware/face_follow/`](./firmware/face_follow/) |

---

## Repository Structure

```text
AURA-X5/
├── README.md                              # Dual-end overview, Stage 3 live demo & quick start
├── LICENSE                                # MIT License
├── ROADMAP.md                             # Stage 1–3 milestones & task board
├── interfaces.json                        # Hardware 40-pin zero-conflict pinout & protocol spec
├── contracts/
│   └── aura-contract.json                 # Unified PC ↔ RDK X5 cross-language capability & sync contract
├── desktop-console/                       # Native PC Desktop Console (Tauri 2 + Rust + React + Vite)
│   ├── src/                               # Unified Timeline Calendar, LiveVision, AuraLiveDashboard, Companion sync UI
│   ├── src-tauri/                         # Rust backend: SQLCipher DB, encrypted RDK X5 sync, screen observer, execution gate
│   ├── browser-extension/                 # Companion Chromium extension for structured web/chat archiving
│   └── radar-engine/                      # Public opportunity & hackathon deadline tracker
├── ros2_ws/
│   └── src/aura_x5_ros/                   # ROS 2 Humble / TogetherROS 4-node package & launch files
├── firmware/                              # RDK X5 drivers, BPU vision, face_follow/, turntable, agent_hub & USB Gadget
├── services/                              # On-board modular services: gesture/ (SEN0202), voice/ (ASR/TTS), rdk-perception/
├── ui_web/                                # Self-contained 60 FPS 7" HDMI touch kiosk UI (companion, calendar, telemetry)
├── docs/
│   ├── AURA_CORE_INTERACTION_SPEC.md      # L1/L2/L3 anti-drift product & UX north star
│   ├── STAGE1_IGNITE.md                   # Stage 1 bring-up, sensor & first AI evidence
│   ├── PROPOSAL.md / ARCHITECTURE.md      # Stage 2 concept, data-flow & ROS 2 design
│   ├── ENGINEERING_PLAN.md                # Stage 2 BOM, schedule & risk register
│   ├── BENCHMARKS_AND_SAFETY.md           # Stage 3 BPU concurrent benchmarks, calibration & e-stop safety
│   ├── FACE_FOLLOW.md                     # Closed-loop visual face-following engineering guide
│   └── evidence/
│       ├── stage1/                        # Stage 1 hardware bring-up & YOLO11n BPU proof
│       └── stage3/                        # Stage 3 live demo MP4, preview GIF, HD keyframes & BPU JSON logs
├── electronics/                           # KiCad 9.0.7 schematics/PCB, DRC=0 validation, BOM & Gerber zip
├── mechanical/                            # CadQuery 2.8.0 STEP assembly & watertight 3D-print STLs
├── scripts/                               # Deployment, hardware probe & concurrent BPU benchmark tools
├── verification/                          # Automated unit test suite & physical bring-up checklist
└── showcase_pr/                           # Official challenge repository PR submission file
```

---

## Hardware Editions Supported

1. **Stage 3 Integrated 7" Companion + Motorized Turntable Build (Current Live Hardware)** — RDK X5 8GB + 7-inch touch display + 3D-printed enclosure on motorized turntable + top-mounted SEN0202 3D air-gesture sensor + wired UART camera for closed-loop face following + onboard voice I/O (`docs/evidence/stage3/`).
2. **Embodied Dual-Eye Companion Prototype (Stage 1 Bring-Up)** — 3D-printed expressive robot head with dual glowing eye displays driven by RDK X5 + dual ESP32 + Arduino Uno + on-board I2S audio/mic (`docs/evidence/stage1/`).
3. **V1 Custom Carrier HAT (`aura_x5_hat`) + 3.5" SPI Touch + V2 Solderless HDMI Edition** — Complete 2-layer KiCad 9.0.7 PCB (32 parts, 36 nets, 0 DRC errors, Gerber & JLCPCB BOM ready) + 3 watertight CadQuery STL parts + zero-solder 40-pin DuPont HDMI guide (`docs/02_manufacturing_and_assembly.md`, `docs/03_hdmi_solderless_guide.md`).

| Stage 1 Live RDK X5 Bring-Up | Stage 1 Dual-Eye Prototype |
|---|---|
| ![RDK X5 Hardware](./docs/evidence/stage1/02a_rdk_x5_hardware_bringup.jpg) | ![Embodied Dual-Eye Prototype](./docs/evidence/stage1/02b_embodied_dual_eye_prototype.jpg) |

---

## Quick Start (Dual-End: RDK X5 + Desktop Console)

### Prerequisites & Pinned Versions
- **RDK X5**: Official RDK OS (Ubuntu 22.04 / Linux 6.1.83), TogetherROS / ROS 2 Humble, `hbm_runtime 1.24.5` (HBRT `3.15.55.0`), Python 3.10+, `websockets`, `numpy`, `pillow`, `Hobot.GPIO`.
- **Host PC (Windows 11 / Linux / macOS)**: Node.js 20+ (tested on Node 24.14.0), Rust toolchain (for Tauri 2 native build), Python 3.10+.
- **Secrets Policy**: Never commit board credentials or API keys. Pass them exclusively via environment variables (`RDK_HOST`, `RDK_USER`, `RDK_PASS`, `MODELSCOPE_API_KEY`, `ZHIPU_API_KEY`).

### 1. Clone & Verify Board Contracts Locally
```bash
git clone https://github.com/147qaz258-ead/AURA-X5.git
cd AURA-X5
python3 verification/test_aura_x5.py
```

### 2. Run the Native Desktop Console (`desktop-console/`)
```bash
cd desktop-console
npm install
# Launch Vite dev preview or full Tauri 2 native desktop app:
npm run dev
# Or build native desktop binary (requires Rust + MSVC / WebView2 on Windows):
npm run tauri dev
```
The Desktop Console automatically discovers paired RDK X5 nodes on the LAN (or connects via configured USB-C/LAN endpoint) to stream live vision telemetry, 3D pose state, and encrypted bidirectional calendar sync.

### 3. Deploy & Launch RDK X5 Edge Services + ROS 2
```bash
# Deploy board runtime (set env vars first; never hardcode passwords)
export RDK_HOST="192.168.128.10"
export RDK_USER="root"
export RDK_PASS="<your-rdk-password>"
python3 scripts/rdk_probe.py
python3 scripts/deploy_to_rdk.py

# On RDK X5: build & launch 4-node ROS 2 Humble graph
source /opt/tros/humble/setup.bash
cd ros2_ws
colcon build --packages-select aura_x5_ros
source install/setup.bash
ros2 launch aura_x5_ros aura_x5.launch.py
```

Open the 7" HDMI companion kiosk display on RDK X5 (auto-started by `aura-x5-hdmi.service`):
```bash
chromium-browser --kiosk --app=http://127.0.0.1:18080
```

### 4. Run Concurrent BPU Benchmark (Stage 3 Evidence)
```bash
# On RDK X5: runs continuous BPU inference + concurrent telemetry/UI loop for 35s
python3 scripts/benchmark_bpu_concurrent.py \
  --model /app/multimedia_samples/sunrise_camera/Platform/x5/model_zoom/yolo11n_detect_bayese_640x640_nv12.bin \
  --duration 35 \
  --out docs/evidence/stage3/bpu_yolo_benchmark.json
```

### 5. Safe Stop & Emergency Recovery
- **Emergency Stop (Physical)**: Press the **Kill-Switch** button (GPIO Pin 7). `SafetyGatedAgentCore.trigger_kill_switch()` immediately latches `kill_latched=True`, aborts all pending/active action queues, and writes an 8-byte all-zero HID release report (`0x00 * 8`) to `/dev/hidg0` so no keys ever stick.
- **Graceful Shutdown**: Press `Ctrl+C` in the `ros2 launch` terminal (node shutdown hooks release HID keys and stop PWM fan/buzzer cleanly).
- **Recovery After Kill-Switch**: Inspect the pending action log, clear the safety latch explicitly via `/aura/reset_kill_latch` ROS 2 service (or restart `safety_gate_node`), and verify `/dev/hidg0` is idle before resuming.

---

## Troubleshooting

| Symptom | Root Cause | Fix |
|---|---|---|
| `BPUUnavailableError: hbm_runtime unavailable` | Running on host PC instead of RDK X5, or model `.bin`/`.hbm` path missing | Run on RDK X5 and confirm model path via `find /app -name '*.bin' -o -name '*.hbm'`. AURA-X5 intentionally fails fast and **never silently falls back to CPU** |
| `PermissionError: Invalid approval source` | Software/remote API attempted to bypass physical approval gate | Approval must originate from `ec11_press`, `xpt2046_touch`, or `hdmi_local_confirm` |
| Desktop Console shows device offline | PC and RDK X5 on different subnets or `aura-x5-hdmi.service` stopped | Verify `systemctl status aura-x5-hdmi.service` on RDK X5 and check port `18080` / `8765` reachability; offline local calendar cache remains usable on the 7" console |
| `/dev/hidg0` missing on RDK X5 | USB-C OTG port not configured in peripheral gadget mode | Ensure USB-C data cable is connected to OTG port and run `sudo bash firmware/usb_gadget_setup.sh` |
| ROS 2 nodes cannot see each other across terminals | ROS 2 environment not sourced or mismatched `ROS_DOMAIN_ID` | Run `source /opt/tros/humble/setup.bash && source ros2_ws/install/setup.bash` in every terminal |
