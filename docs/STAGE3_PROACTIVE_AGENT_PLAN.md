# AURA-X5 Stage 3 终极开发与冲刺计划（DSH 真实智能体 + 多模态视觉 + 具身桌宠）

> **当前日期：** 2026-12-09 · **比赛终版截止：** 2026-12-15 23:59（剩余 6 天）  
> **核心理念：** 从“规则提醒脚本”升级为 **「RDK X5 边缘 BPU 感知 + 智谱免费 VLM 语义读图 + 定制版 DSH 真正干活的智能体 + 7 寸二次元具身桌宠」** 端云协同完整产品。

---

## 0. 官方 Stage 3 规则合规性核验（端云协同是否符合本地模型要求？）

对照官方 [`stages/stage3-launch.md`](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/blob/main/stages/stage3-launch.md) 与 [`docs/faq.md`](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter/blob/main/docs/faq.md)：
- **官方硬性要求**：
  - *"One or more AI models running on the board."*（至少一个 AI 模型在开发板本地运行）
  - *"BPU acceleration for at least one significant model. Continuous real-time inference rather than a single-frame run. Two concurrent workloads, such as detection plus tracking or speech recognition plus UI update."*
- **本项目合规证明**：
  - **本地 BPU 底座（100% 满足且超额达标）**：RDK X5 板载 10-TOPS Bayes BPU 持续实时运行 `yolo11n_detect_bayese_640x640_nv12.bin`（实测 **51.12 FPS / 15.48 ms**，35.41s 连续）与 `mobilenetv2_224x224_nv12.bin`（实测 **471.73 FPS / 1.88 ms**，35.09s 连续），并并发运行 UI 渲染、ROS 2 四节点总线与硬件遥测，**断网情况下本地 BPU 感知与物理安全门控依然独立运行**；
  - **端云协同增益（官方完全允许）**：在本地 BPU 完成高频实时视觉筛选与隐私拦截后，仅在需要深层语义理解（读懂报错、长文档摘要、复杂 Agent 任务编排）时按需调用智谱免费 VLM 与 DSH Agent，兼顾边缘实时性、隐私安全与复杂任务能力。

---

## 一、端云协同总体架构

```mermaid
flowchart LR
    PC["PC 桌面观察层 (12 FPS 变化检测 + 隐私防火墙)"] -->|"脱敏截图/窗口"| BPU["RDK X5 10-TOPS BPU (YOLO11n 边缘初筛 51 FPS)"]
    BPU -->|"有意义变化 / 手动触发"| VLM["智谱免费 VLM (GLM-4V-Flash 语义读图理解)"]
    VLM -->|"结构化意图 + 报错/要点"| DSH["定制版 DSH Agent 引擎 (dsh 0.2.2 + Memory + Taskboard)"]
    DSH <-->|"plugins/aura-rdk-bridge"| RDKUI["RDK X5 7.0 寸二次元桌宠 UI (3 角色动画 + 今日记忆 + 任务看板)"]
    RDKUI <-->|"串口/I2C/GPIO"| HW["物理具身层 (MG996R 旋转底座 + SEN0202 手势 + 红蓝键 + 语音播报)"]
```

### 视觉理解双层分工
- **L1 本地边缘层（RDK X5 10 TOPS BPU）**：持续低功耗跑 `yolo11n_detect_bayese_640x640_nv12.bin` + 隐私窗口本地硬拦截（密码/支付/锁屏绝不外传图片）。
- **L2 多模态语义层（智谱免费 VLM，如 `glm-4v-flash` / `glm-4.1v-thinking-flash`）**：当屏幕发生实质变化（经过 60 秒防打扰去重）或用户点击「看一眼画面」时，送入清晰窗口图输出结构化 JSON（`scene`、`memory_note`、`proactive_action`、`pet_mood`），彻底超越纯 OCR。

---

## 二、针对性定制改造 `dsh`（让它真正替你干活）

项目本地已预装 `dsh 0.2.2-rc.2`、持久记忆插件 `dsh-plugin-memory (0.19.5)` 与任务看板 `@shengsheng/dsh-taskboard (0.1.11)`，分 4 项定制改造：

1. **多模型 Provider 路由层（`apps/dsh-profile/providers.patch.yml`）**：
   - 新增智谱 BigModel 多模态视觉 Provider（`https://open.bigmodel.cn/api/paas/v4`，`glm-4v-flash`，`image_input: true`）与用户提供的主力推理模型。
   - **安全红线**：所有 API Key 仅走环境变量注入（`ZHIPU_API_KEY`、`MODELSCOPE_API_KEY` / `DEEPSEEK_API_KEY`），严禁写入代码或提交 Git。
2. **新建 `dsh` 具身桥接插件 `plugins/aura-rdk-bridge/`**：
   - 注册 6 个专属工具：`aura_push_card`（推送结果卡片到 7 寸屏）、`aura_set_pet_state`（切桌宠动画与底座转头）、`aura_inspect_screen_vlm`（BPU + VLM 读图）、`aura_record_memory`（写入 `dsh-plugin-memory` 与每日 Markdown 日记）、`aura_sync_taskboard`（同步 `@shengsheng/dsh-taskboard` SQLite 任务状态到 7 寸屏）、`aura_request_safe_exec`（高风险执行动作必须走 RDK X5 物理/触屏确认门控）。
3. **主动事件驱动桥（`plugins/screen-capture/` + `aura_x5/host/pc_live_agent.py`）**：
   - 12 FPS 本地变化检测 → 敏感窗口拦截 → RDK X5 BPU 边缘校验 → 智谱 VLM 语义理解 → 写入长期记忆并交由 `dsh` 后台预判处理 → 完成后唤醒 7 寸桌宠汇报。
4. **7 寸纯中文二次元桌宠 UI 升级（`aura_x5/ui_web/index.html`）**：
   - 保留 3 位动画桌宠（DeepSeek 鲸鱼娘 / ChatGPT 白龙娘 / Gemini 双子猫娘），扩展「贴心汇报（带一键复制与派活按钮）」「今日记忆（持久不丢）」「任务看板（直连 DSH Taskboard）」「桌面画面与云台传感器」四页闭环，并接入板载 `ES8326` 语音播报。

---

## 三、开发分阶段实施清单（12.10 – 12.15）

| 阶段 | 日期 | 核心交付任务 | 验收标准 |
|---|---|---|---|
| **Phase 1：VLM 读图 + 持久记忆** | **12.10** | 1. 接入智谱免费 VLM (`glm-4v-flash`) 模块（含隐私防火墙与 60s 去重）<br>2. 升级本地持久化每日记忆库（SQLite + Markdown） | 切到报错终端或网页，3 秒内 7 寸屏弹出真正读懂画面的中文总结/排错卡片，点「好的」一键复制结果 |
| **Phase 2：DSH 定制插件与双向干活** | **12.10 – 12.11** | 1. 更新 `providers.patch.yml` 接入用户模型 + 智谱 VLM<br>2. 实现 `plugins/aura-rdk-bridge/` 打通 `dsh` ↔ RDK X5 ↔ Taskboard / Memory<br>3. 7 寸屏新增「任务看板」与「一键派活给 DSH」 | 在 7 寸屏点按钮或主动触发派活，`dsh` 后台真实处理并建任务卡，办完桌宠自动比心汇报 |
| **Phase 3：语音播报 + 现有硬件联调** | **12.12** | 1. 接入中文语音播报（ES8326 / 轻量 TTS）<br>2. 接入 `MG996R` + Arduino 底座、`SEN0202` 手势、`SEN0192` 存在、`SEN0291` 功率计 / `DFR0067` 温湿度<br>3. 更新 `verification/physical_test_plan.csv` 实测表 | 挥手切角色/确认、人来转头、隐私侧身、7 寸屏显示真实传感器数据、汇报带语音 |
| **Phase 4：视频录制 + 发文 + 终版提交** | **12.13 – 12.15** | 1. 录制 3–7 分钟 1080p Stage 3 演示视频（含 ≥30s 连续 BPU + DSH 干活 + 硬件/安全门控）<br>2. 发布 9 篇 Advocator 文章并存档链接与阅读截图<br>3. 更新文档并提交 Stage 3 终版 Showcase PR | 12 月 15 日 23:59 前官方 PR 全部闭环 |

---

## 四、文件级改动清单
- `aura_x5/host/vlm_vision.py`（新增）：智谱 VLM / OpenAI 兼容多模态读图客户端 + 隐私拦截；
- `aura_x5/host/memory_store.py`（新增）：本地持久化每日记忆库（SQLite + Markdown 导出）；
- `aura_x5/host/pc_live_agent.py` & `proactive_engine.py`（升级）：接入 VLM 语义理解、剪贴板执行与 DSH 派活；
- `apps/dsh-profile/providers.patch.yml`（升级）：加入智谱 `zhipu` 多模态 Provider 及用户主力模型；
- `plugins/aura-rdk-bridge/`（新增）：定制 `dsh` Cordis 插件，双向打通 DSH 与 RDK X5；
- `aura_x5/firmware/hdmi_server.py` & `ui_web/index.html`（升级）：新增任务看板、派活入口、语音播报与传感器数据展示；
- `aura_x5/verification/test_aura_x5.py`（扩展）：补齐 VLM、记忆持久化、DSH 桥接与物理测试校验。
