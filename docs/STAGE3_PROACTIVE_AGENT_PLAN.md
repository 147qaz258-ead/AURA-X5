# AURA-X5 完整功能技术路线与 Stage 3 终极开发计划

> **最后更新：** 2026-12-10  
> **核心定位：** 充分释放 **RDK X5 8GB 统一内存 + 10 TOPS Bayes-E BPU** 的端侧全栈能力，与 PC 端 **定制版 DSH Agent + 智谱多模态 VLM** 组成**「端侧全离线具身小脑 + PC 端强推理执行大脑」**完整主动智能体产品。  
> **工程原则：** 不做缩水版 Demo，按完整可竞争的产品架构推进；端侧所有模块均为真实 BPU / ARM 本地推理（断网独立闭环），绝不造假、不降级凑数。

---

## 0. 官方 Stage 3 规则合规性核验

对照官方 [`stages/stage3-launch.md`](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/blob/main/stages/stage3-launch.md) 与 [`docs/faq.md`](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/blob/main/docs/faq.md)：
- **官方硬性要求**：
  - *"One or more AI models running on the board."*（板端运行一个或多个 AI 模型）
  - *"BPU acceleration for at least one significant model. Continuous real-time inference rather than a single-frame run. Two concurrent workloads, such as detection plus tracking or speech recognition plus UI update."*
- **本项目实测与规划达标情况**：
  - **已实测达标底座**：RDK X5 10-TOPS BPU 已完成 ≥35 s 连续双并发压测——`yolo11n_detect_bayese_640x640_nv12.bin` **51.12 FPS / 15.48 ms**、`mobilenetv2_224x224_nv12.bin` **471.73 FPS / 1.88 ms**（SoC 最高 52.1 °C），ROS 2 Humble 4 节点 / 12 话题在线；
  - **8GB 深度挖掘升级**：进一步在板端落地 **BPU YOLO11-Pose 姿态追踪 + BPU CLIP 跨模态检索 + BPU PaddleOCR + SenseVoice 离线情绪语音 + `hobot_llamacpp` 本地 Qwen2.5-1.5B / InternVL2.5-1B 离线大模型**，在断网情况下即可完成完整的“看、听、想、说、动”具身交互；
  - **端云协同增益**：联网时无缝联动 PC 端 **智谱免费 VLM（`glm-4v-flash`）** 与 **定制版 DSH Agent**，承担复杂 4K 屏幕深度理解、跨工具代码/文档执行与长期任务看板闭环。

---

## 一、总体架构：端侧 8GB 全栈离线小脑 + PC 端 DSH 执行大脑

```mermaid
flowchart TB
    subgraph EDGE["RDK X5 8GB 本地全离线闭环（10 TOPS BPU + 8 核 A55 + ROS 2 Humble）"]
        direction TB
        CAM["MIPI / USB 摄像头"] --> POSE["BPU: YOLO11-Pose 17关键点\n(坐姿/挥手/头部坐标 → 转头跟随)"]
        CAM --> CLIP["BPU: CLIP 视觉编码器\n(零样本场景识别 + 本地以文搜图)"]
        CAM --> YOLO["BPU: YOLO11n 检测\n(目标感知 51 FPS)"]
        MIC["麦克风 / USB 音频"] --> ASR["SenseVoice 本地 ASR\n(中英识别 + 语气情绪检测)"]
        ASR --> LLLM["hobot_llamacpp 本地大模型\n(Qwen2.5-1.5B / InternVL2.5-1B)"]
        CLIP --> LLLM
        POSE --> GATE["ROS 2 安全门控与情绪状态机\n(/aura/safety_gate)"]
        LLLM --> TTS["sherpa-onnx / Matcha-TTS\n(本地中文语音播报)"]
        GATE --> UI["7.0 寸二次元桌宠 UI\n(3角色动画 / 记忆 / 任务看板 / 云台)"]
        GATE --> HW["物理具身层\n(MG996R 旋转底座 + SEN0202 手势 + SEN0192 存在 + 红蓝键 + 功率/温湿度)"]
    end

    subgraph PC["PC 端深度语义与真实执行层（Windows + Portable DSH）"]
        direction TB
        SCR["PC 桌面观察层\n(12 FPS 变化检测 + 隐私防火墙)"] --> VLM["智谱免费 VLM (glm-4v-flash)\n(4K 复杂代码/报错/论文深度读图)"]
        VLM --> MEM["持久化记忆引擎\n(SQLite + 每日 Markdown + dsh-plugin-memory)"]
        VLM --> DSH["定制版 DSH Agent (dsh 0.2.2)\n(代码/文档/Shell/Taskboard 真实执行)"]
        MEM <--> DSH
    end

    LLLM <-->|"局域网 WebSocket / plugins/aura-rdk-bridge\n(复杂任务上云/派给 DSH，结果回推 7 寸屏审批)"| DSH
    SCR -->|"脱敏低频帧 + 窗口上下文"| UI
```

---

## 二、RDK X5 8GB 内存与算力预算表（工程级防 OOM 规划）

RDK X5 8GB 统一内存扣除 Ubuntu + X11 Kiosk + ROS 2 基础开销（约 **1.8 GB**）后，可用预算约 **6.2 GB**。为保证 7×24 小时稳定不 OOM、芯片不过热降频，采用**常驻层 + 按需调度层**双轨预算：

| 模块 | 运行引擎 / 仓库来源 | 加速单元 | 内存占用估算 | 调度模式 | 核心职责 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 系统 + ROS 2 Humble + 7 寸 Kiosk UI | Ubuntu 22.04 + Chromium Kiosk + `aura_x5_ros` | CPU / GPU | ~1.8 GB | 常驻 | 桌面渲染、12 话题总线、安全仲裁 |
| `YOLO11n` + `YOLO11-Pose`（17 关键点） | `rdk_model_zoo`（`rdk_x5` 分支 `.hbm/.bin`） | **BPU (10 TOPS)** | ~0.35 GB | 常驻（分时/双流） | 目标检测、低头驼背久坐提醒、挥手识别、人脸水平坐标驱动 MG996R 转向 |
| `CLIP` 跨模态检索 + `PaddleOCR` | `rdk_model_zoo`（`samples/vision/clip`, `paddleocr`） | **BPU + ONNX** | ~0.50 GB | 常驻 / 触发 | 零样本场景感知（写代码/论文/离开）、本地历史截图“以文搜图”、断网提字 |
| `SenseVoice` ASR + `sherpa-onnx` TTS | `D-Robotics/magicbox_audio_io` / `sensevoice_ros2` | CPU / ONNX | ~0.55 GB | 常驻 | 离线中文语音识别 + **语气情绪识别**（开心/焦虑/叹气）+ 桌宠语音回应 |
| `Qwen2.5-1.5B-Instruct-Q4` 或 `InternVL2.5-1B` | `D-Robotics/hobot_llamacpp`（`tros-humble-hobot-llamacpp`） | **BPU 视觉 + 8核 CPU** | ~1.5–2.2 GB | 常驻（单模型激活，可热切换） | 纯离线日常陪伴对话、隐私敏感内容本地总结、简单意图直出、复杂任务路由给 DSH |
| **合计峰值占用** | — | — | **~4.7–5.4 GB** | 留足 **≥2.5 GB** 缓冲 | 严控 OOM，配合散热片+风扇与 5V/5A 稳定供电 |

---

## 三、完整功能模块设计与分阶段研发路线

### Phase 1：PC 端多模态 VLM 语义读图 + 持久化记忆库（随时可开工，不依赖板子在线）
1. **智谱多模态 VLM 读图引擎（`aura_x5/host/vlm_vision.py`）**
   - 接入 OpenAI 兼容多模态接口（默认智谱免费 `glm-4v-flash` / `glm-4.1v-thinking-flash`，支持切换任意兼容 VLM）。
   - **隐私防火墙前置**：密码管理器、银行/支付、微信私聊、锁屏等命中黑名单时本地直接拦截，**零外传、立即切桌宠「隐私回避」姿态**。
   - 60 秒防打扰去重 + 画面实质变化触发，输出严格结构化 JSON：`scene`（当前在做什么）、`summary`（中文摘要）、`memory_note`（值得记下的事）、`proactive_action`（建议动作与一键复制内容）、`pet_mood`（对应桌宠表情）、`dispatch_to_dsh`（是否需要交给 DSH 后台干活）。
2. **双模持久化记忆库（`aura_x5/host/memory_store.py`）**
   - SQLite（`aura_x5/logs/memories/aura_memory.db`）结构化索引 + 每日可读 Markdown 日记（`aura_x5/logs/memories/YYYY-MM-DD.md`）。
   - 支持按时间、关键词、场景标签检索，后续与板端 BPU `CLIP` 向量索引打通实现**图文混合记忆检索**。
3. **主动引擎与剪贴板执行闭环（`aura_x5/host/proactive_engine.py` & `pc_live_agent.py`）**
   - 替换原有的纯正则/OCR 触发，串联 `画面变化 → 隐私拦截 → VLM 语义理解 → 写记忆 → 推卡片到 7 寸屏`。
   - 7 寸屏点击「好的/采纳」时，PC 端自动将修复命令/摘要写入剪贴板或直接派发给 DSH 执行。

---

### Phase 2：深度定制 DSH Agent 与 `aura-rdk-bridge` 双向执行闭环
项目本地已集成便携式 `dsh 0.2.2-rc.2`、`dsh-plugin-memory (0.19.5)` 与 `@shengsheng/dsh-taskboard (0.1.11)`，完成以下 4 项定制开发：
1. **多模型 Provider 路由（`apps/dsh-profile/providers.patch.yml`）**
   - 配置 `zhipu` 多模态视觉 Provider（`image_input: true`）及用户提供的主力推理模型。
   - **安全红线**：所有 API Key 仅通过环境变量注入（`ZHIPU_API_KEY` 等），严禁硬编码进任何仓库文件。
2. **专属具身桥接插件（`plugins/aura-rdk-bridge/`）**
   - 注册 6 个 Cordis 工具，让 DSH 直接“长出眼睛、表情、底座和审批门控”：
     - `aura_push_card`：向 RDK X5 7 寸屏推送中文汇报/建议/任务完成卡片；
     - `aura_set_pet_state`：控制 7 寸屏二次元桌宠表情动作（待机/工作/开心/害羞/隐私）与 MG996R 底座转头角度；
     - `aura_inspect_screen_vlm`：主动抓取 PC 当前画面并调用 VLM 理解；
     - `aura_record_memory`：双向写入 `dsh-plugin-memory` 与本地每日 Markdown 记忆；
     - `aura_sync_taskboard`：读取并同步 `@shengsheng/dsh-taskboard` SQLite 中的待办/进行中/已完成任务到 7 寸屏；
     - `aura_request_safe_exec`：所有高风险操作（删文件、发外网、改关键配置）必须先推送到 RDK X5 物理蓝键 / 7 寸屏人工确认，超时或红键即拒绝。
3. **7 寸纯中文二次元桌宠 UI 完整升级（`aura_x5/ui_web/index.html` & `hdmi_server.py`）**
   - 保留 3 位动画桌宠（DeepSeek 鲸鱼娘 / ChatGPT 白龙娘 / Gemini 双子猫娘），完整打通 4 大交互页：
     - **贴心汇报**：VLM 建议卡片 + 一键复制 + 一键派活给 DSH；
     - **今日记忆**：持久化记忆时间线 + 按词/以文搜图检索；
     - **任务看板**：直连 `dsh-taskboard`，实时显示 DSH 后台干活进度，办完自动比心播报；
     - **具身状态**：MG996R 底座转向控制 + BPU 多模型算力/温度/帧率 + 真实传感器数据面板。

---

### Phase 3：RDK X5 8GB 板端全栈 AI 能力部署（榨干 10 TOPS BPU + 8GB 内存）
在 RDK X5 联网后逐一落地并纳入 `aura_x5_ros`（ROS 2 Humble）统一管理：
1. **BPU 姿态与坐姿具身追踪（`YOLO11-Pose`）**
   - 从 `rdk_model_zoo`（`rdk_x5` 分支）部署预编译 `yolo11n-pose` BPU 模型。
   - 新增 ROS 2 节点 `/aura_pose_tracking_node`，输出 `/aura/user_pose`（头部水平偏移、低头驼背持续时长、挥手动作）：
     - 头部左右移动 → 平滑驱动 **MG996R 旋转底座**跟随注视你；
     - 连续低头驼背超阈值 → 桌宠主动抬头提醒休息喝水；
     - 对摄像头挥手 → 免触控切换桌宠角色或确认提醒。
2. **BPU 跨模态图文检索（`CLIP`）与离线 `PaddleOCR`**
   - 部署 `rdk_model_zoo` 的 `samples/vision/clip`（BPU 图像编码 + ONNX 文本编码）与 `samples/vision/paddleocr`。
   - 为本地每条关键画面记忆建立 512 维向量索引，支持离线**零样本场景识别**与**“以文搜图”记忆回溯**。
3. **板端全离线情绪语音闭环（`SenseVoice` + `sherpa-onnx TTS`）**
   - 基于 `D-Robotics/magicbox_audio_io` / `sensevoice_ros2` 与 `sherpa-onnx`（Matcha-TTS / VITS 中文模型）构建 `/aura_voice_node`：
     - 离线唤醒 + 中文语音识别 + **情绪标签识别**（开心/焦虑/疲惫/叹气）；
     - 桌宠开口用自然中文播报主动提醒、任务结果与情绪安抚。
4. **板端离线大模型（`hobot_llamacpp`：`Qwen2.5-1.5B` / `InternVL2.5-1B`）**
   - 安装/编译 `tros-humble-hobot-llamacpp`（`-DPLATFORM_X5=ON`），部署量化后的 `Qwen2.5-1.5B-Instruct-Q4` 与 `InternVL2.5-1B`：
     - **纯离线模式（拔掉网线也能完整演示）**：语音提问 / 摄像头看物 → 本地 LLM/VLM 推理 → 语音 + 7 寸屏二次元桌宠回复；
     - **端云智能路由**：本地 LLM 先做轻量意图分类，闲聊/隐私/简单问答板端秒回，复杂工程任务自动转发给 PC 端 **DSH Agent** 执行。

---

### Phase 4：物理具身硬件联调与真实台架测试
使用现有硬件库完整落地，不空谈参数，全部以真实台架实测记录写入 `aura_x5/verification/physical_test_plan.csv`：
1. **旋转底座**：`MG996R`（180° 金属齿）+ Arduino Uno + DFRobot Gravity IO 扩展板，运行 `aura_x5/firmware/arduino_turntable/arduino_turntable.ino`（S 曲线平滑转向 + `30°..150°` 线缆保护硬限位 + 隐私侧身避让）。
2. **物理交互与环境感知传感器**：
   - `SEN0202`（3D 手势传感器）：挥手切角色 / 隔空确认；
   - `SEN0192`（微波人体存在传感器）：人来自动唤醒转头迎宾，离开自动休眠；
   - 红/蓝物理按键（D2/D3）：硬件级确认与紧急隐私屏蔽/急停；
   - `SEN0291`（INA219 功率计）+ `DFR0067`（温湿度）：实时监测整机功耗与桌面环境并上报 `/aura/env_telemetry` 与 7 寸屏。
3. **压测与热稳定性**：补充全栈并发（BPU + 语音 + 本地大模型 + UI + 串口云台）连续 ≥35 s 实测数据至 `docs/BENCHMARKS_AND_SAFETY.md`。

---

### Phase 5：系统级验收、高质量展示素材与终版交付
1. **自动化与真机回归测试**：扩展 `aura_x5/verification/test_aura_x5.py`，覆盖 VLM 契约、隐私防火墙、记忆持久化、DSH 桥接协议、ROS 2 话题与无硬编码密钥红线。
2. **完整演示视频（1080p，3–7 分钟）**：
   - 片段 1：RDK X5 8GB **纯离线断网演示**（BPU Pose 坐姿追踪 + MG996R 转头 + SenseVoice 语音情绪对话 + `hobot_llamacpp` 本地大模型看图问答）；
   - 片段 2：**端云协同 DSH 真实干活演示**（PC 写代码报错 → 智谱 VLM 读图 → DSH 自动定位修复并更新 Taskboard → 7 寸屏二次元桌宠弹窗审批 → 物理蓝键确认执行）；
   - 片段 3：**隐私与安全门控演示**（切到密码/敏感界面 → 本地瞬间拦截、底座侧身回避、桌宠捂眼）；
   - 片段 4：**≥35 s 连续 BPU 多模型并发压测 + ROS 2 实时监控**。
3. **社区推广与官方提交**：发布 9 篇高质量技术文章（`docs/advocator_posts/01..09`）并存档链接与数据，完善文档后提交 Stage 3 终版 Showcase PR。

---

## 四、文件级改动总览

| 所属端 | 路径 | 状态 | 职责 |
| :--- | :--- | :---: | :--- |
| PC 宿主 | `aura_x5/host/vlm_vision.py` | 新增 | 智谱 VLM / OpenAI 兼容多模态读图 + 隐私防火墙 + 结构化输出 |
| PC 宿主 | `aura_x5/host/memory_store.py` | 新增 | SQLite + 每日 Markdown 持久化记忆库 + 检索接口 |
| PC 宿主 | `aura_x5/host/pc_live_agent.py` & `proactive_engine.py` | 升级 | 接入 VLM 语义理解、剪贴板自动执行、DSH 派活与局域网发现加固 |
| DSH 定制 | `apps/dsh-profile/providers.patch.yml` | 升级 | 接入 `zhipu` 多模态 Provider 与用户主力推理模型（纯环境变量密钥） |
| DSH 定制 | `plugins/aura-rdk-bridge/` | 新增 | 定制 Cordis 插件，注册 6 个具身桥接工具，双向打通 DSH ↔ RDK X5 |
| RDK X5 端 | `aura_x5/firmware/bpu_pose_clip.py` | 新增 | BPU `YOLO11-Pose` 坐姿/挥手追踪 + BPU `CLIP` 跨模态检索与本地向量库 |
| RDK X5 端 | `aura_x5/firmware/voice_engine.py` | 新增 | `SenseVoice` 离线语音情绪识别 + `sherpa-onnx` 中文 TTS 播报 |
| RDK X5 端 | `aura_x5/firmware/local_llm_router.py` | 新增 | 对接 `hobot_llamacpp`（Qwen2.5-1.5B / InternVL2.5-1B）与端云意图分流 |
| RDK X5 端 | `aura_x5/ros2_ws/src/aura_x5_ros/` | 升级 | 新增姿态追踪、语音交互、本地大模型与环境遥测 ROS 2 节点 |
| RDK X5 端 | `aura_x5/firmware/hdmi_server.py` & `ui_web/index.html` | 升级 | 7 寸纯中文二次元桌宠 UI：记忆检索、任务看板、派活入口、云台与传感器面板 |
| 硬件与测试 | `aura_x5/verification/test_aura_x5.py` & `physical_test_plan.csv` | 升级 | 补齐端云全链路自动化单测与 8 项物理台架实测记录 |
