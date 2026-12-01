# 用 Python 代码画一台 15° 桌面 AI 终端：CadQuery 2.8.0 参数化外壳、散热风道与 Mesh 封闭性自动化校验

![封面图：CadQuery 参数化 3D 打印外壳爆炸图与散热风道](./covers/cover_06_cadquery_enclosure.jpg)

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 机械结构工程分享（第 6 篇）。  
> - 官方赛事仓库：[D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - D-Robotics 开发者文档：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)  
> - AURA-X5 开源仓库（含 `generate_mechanical.py`、`STEP` 与可直接切片的 `STL`）：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

> **配图建议（发布平台上传时直接选用仓库内实图）：**  
> 1. 16:9 专属封面图：`aura_x5/docs/advocator_posts/covers/cover_06_cadquery_enclosure.jpg`  
> 2. 真实 CadQuery 装配渲染图：`aura_x5/mechanical/cad_preview.png`

---

## 一、为什么机器人结构件用 Python（CadQuery）写，比纯鼠标拉模更好？

为 **D-Robotics RDK X5** 设计桌面级 AI 终端 **AURA-X5** 时，外壳内部同时塞着一块 `85 × 56 mm` 的 RDK X5 主板、定制载板 `aura_x5_hat`、3.5 寸触摸屏、30×30×7 mm 散热风扇，外加前面板 5 个高密度交互元件（DPDT 隐私开关、红灯、麦克风孔、急停按钮、EC11 编码器）。

用传统鼠标点击式 CAD 软件修改孔距时，一旦 RDK X5 铜柱位置或屏幕开窗公差微调 0.5 mm，后续倒角、布尔切割经常报错重画。所以我们直接采用 **代码即结构（CAD-as-Code）**：用 **`CadQuery 2.8.0` + `trimesh`** 编写单一脚本 `aura_x5/scripts/generate_mechanical.py`，一键生成制造级 `assembly.step`、3 个直接丢进切片软件的 `STL` 打印件，以及自动化 Mesh 封闭性校验报告 `fit_check.json`。

---

## 二、核心结构参数与散热风道设计

整个控制台总包络尺寸控制在紧凑的 **`104 × 114 × 46 mm`**（`WALL = 2.4 mm` 刚性壁厚）：

### 1. 主体底座（`base_shell.stl`）——自下而上的烟囱式主动散热
RDK X5 在持续跑 10 TOPS BPU 并发推理时必须压住核心温升（工程目标 `< 75 °C`）。我们在代码里显式构建了冷热风道：
- **底部冷风进气格栅**：在底板 `XY` 平面阵列切割 7 条 `4.0 × 44.0 mm` 进气百叶槽（`for i in range(-3, 4)`），垫脚抬高后从桌面下方吸入冷空气；
- **顶部后置主动抽风位**：在后顶板中心预留直径 `28.0 mm` 圆形排风口与 `24 × 24 mm` 标准 `M3` 四孔，精准适配 `30 × 30 × 7 mm` 5V PWM 散热风扇；
- **RDK X5 精准定位铜柱**：严格按照 RDK X5 官方 `58.0 × 49.0 mm` 安装孔距生成 4 根高度 `6.0 mm`、内孔 `Ø2.5 mm` 的定位柱；
- **后置全接口通窗**：在背板 `Y = +57 mm` 处开出 `78.0 × 20.0 mm` 后置 I/O 窗口，千兆网口、USB 3.0、HDMI 与 Type-C 供电/OTG 全部直出不干涉。

### 2. 前倾交互面板（`front_console_flat.stl`）——专为“免支撑平整表面”拆件
很多一体式斜面外壳打印时正面悬空需要大量支撑，拆完全是麻点。我们把前面板拆成独立平放件（`104 × 90 × 4 mm`），**正面朝下贴热床打印，完全零支撑**：
- **3.5 寸屏精准内嵌沉台**：正面可视窗 `74.2 × 49.8 mm`，背面切出 `1.8 mm` 深的 `86.2 × 56.4 mm` PCB 沉台，装入屏幕后与前表面齐平；
- **五大物理交互孔位一字排开**（`Y = -24.0 mm`）：
  - `X = -32 mm`：`6.5 × 12.5 mm` DPDT 硬件隐私开关方孔
  - `X = -22 mm`：`Ø3.3 mm` 红色隐私 LED 指示灯孔
  - `X = -12 mm`：`Ø3.0 mm` 麦克风拾音孔
  - `X = 0 mm`：`Ø12.2 mm` 实体 Kill-Switch 急停按钮孔
  - `X = +30 mm`：`Ø7.2 mm` EC11 旋转编码器轴孔（配 `Ø24 × 14 mm` 倒角旋钮 `encoder_knob.stl`）

---

## 三、自动化“可打印性”门禁：拒绝坏面 STL

硬件代码和软件一样需要自动化测试！`generate_mechanical.py` 导出 STL 后会立刻调用 `trimesh` 对每个网格跑封闭性（`is_watertight`）和体积审计，结果写入 `mechanical/fit_check.json`，并被纳入 `verification/test_aura_x5.py` 单元测试中：

```json
{
  "base_shell": {
    "watertight": true,
    "volume_cm3": 72.77,
    "bounds_mm": [104.0, 114.0, 46.0]
  },
  "front_console_flat": {
    "watertight": true,
    "volume_cm3": 19.32,
    "bounds_mm": [104.0, 90.0, 4.0]
  },
  "encoder_knob": {
    "watertight": true,
    "volume_cm3": 5.99,
    "bounds_mm": [24.0, 23.99, 14.0]
  }
}
```

三件总耗材体积仅 **`98.08 cm³`**（PETG / 哑光 PLA+、`0.20 mm` 层高、20% 填充约耗时 4–5 小时即可全套印完）。同时在我们的**蓝发双目机器人原型**上，我们也验证了大尺寸 3D 打印头部与 RDK X5 的融合装配经验。

---

## 四、获取 3D 模型与参数脚本

全部 `STEP`、`STL` 及 Python 建模脚本已在开源仓库提供：
- **官方赛事仓库（RDK 冬季挑战赛）**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)
- **AURA-X5 机械结构文件**：[https://github.com/147qaz258-ead/AURA-X5/tree/main/mechanical](https://github.com/147qaz258-ead/AURA-X5/tree/main/mechanical)

`#D-Robotics` `#RDKChallenge` `#RDKX5` `#CadQuery` `#3D打印` `#开源硬件` `#结构设计`
