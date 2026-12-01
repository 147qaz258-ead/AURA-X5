# RDK X5 开箱、RDK Studio 联网与 10 TOPS BPU（YOLO11n + ES8326 I2S 麦克风）全流程实测实录

![封面图：D-Robotics RDK X5 开箱联网、I2S 麦克风与 YOLO11n BPU 实测](./covers/cover_04_stage1_bringup_yolo11.jpg)

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 开源工程实录第 4 篇。  
> - 官方赛事仓库：[D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - RDK Studio 下载与文档：[https://developer.d-robotics.cc/en/rdkstudio](https://developer.d-robotics.cc/en/rdkstudio)  
> - AURA-X5 开源代码仓库（含 Stage 1 原始日志与实测图）：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

> **配图建议（发布平台上传时直接选用仓库内实图）：**  
> 1. 16:9 专属封面图：`aura_x5/docs/advocator_posts/covers/cover_04_stage1_bringup_yolo11.jpg`  
> 2. RDK Studio + SSH 联机实测图：`aura_x5/docs/evidence/stage1/01_flash_and_ssh.png`  
> 3. 板载 ES8326 I2S 麦克风波形与外设总线：`aura_x5/docs/evidence/stage1/02_sensor_mic_i2s.png`  
> 4. RDK X5 BPU 实测 YOLO11n 检测输出：`aura_x5/docs/evidence/stage1/03_first_ai_yolo11_bpu.png`

---

## 一、为什么 Stage 1 不能只“截个登录界面交差”？

参加 **D-Robotics RDK 冬季挑战赛** 的第一道门槛是 Stage 1（Ignite）：完成系统烧录与联网 SSH、点亮并验证至少一种传感器/外设、在板端跑通第一个真实 AI 任务。

很多新手容易把 Stage 1 当成走过场，但站在系统工程角度，**Stage 1 其实就是整台机器人后续所有模块的“硬件体检单”**——OS 镜像版本、BPU Runtime 版本、I2C/SPI/UART/I2S 设备树节点、USB 外设供电以及板卡温控基线，全都在这一步暴露出来。

本文记录我们在 **AURA-X5** 桌面具身主动式 AI 协作者项目上，对 **D-Robotics RDK X5** 进行零侵入、全真实硬件体检的完整过程与踩坑总结。

---

## 二、RDK Studio 激活与 RDK OS 3.5.0 环境基线验证

使用 **RDK Studio** 烧录官方镜像并通过无线网络接入局域网（SSH 端口 `22`）后，我们执行了标准只读系统核验（原始日志归档于 `docs/evidence/stage1/ssh_bringup.log`）：

```bash
uname -a
cat /etc/version && grep PRETTY_NAME /etc/os-release
lsblk -o NAME,SIZE,TYPE,MOUNTPOINT
ping -c 2 github.com
hrut_somstatus
```

实测拿到以下关键环境基线：
- **内核与架构**：`Linux ubuntu 6.1.83 #1 SMP PREEMPT aarch64 GNU/Linux`
- **系统发行版**：`RDK OS 3.5.0` / `Ubuntu 22.04.5 LTS (Jammy Jellyfish)`
- **存储分区**：`14.8 GB` microSD（`mmcblk1p1` 256M `/boot/config` + `mmcblk1p2` 14.6G `/`）
- **外网连通性**：`ping github.com` 往返时延 `121.686 ms`
- **SoC 温频基线（`hrut_somstatus`）**：
  - 温度：`DDR 45.5 °C` / `BPU 44.3 °C` / `CPU 44.2 °C`
  - 8 核 Cortex-A55 频率区间 `300 – 1500 MHz`
  - **Bayes BPU (`bpu0`)**：锁定 `1000 MHz` 就绪（空载 `ratio=0`）

> **工程提醒**：在公开截图（`01_flash_and_ssh.png`）上传 GitHub 前，记得对客户端左下角账号 ID 或内网敏感凭据区域做遮挡脱敏，同时不要把硬编码密码写进部署脚本。

---

## 三、多总线外设枚举与 ES8326 I2S 麦克风实测

因为我们的目标是在同一块 RDK X5 上驱动双目表情机器人原型（挂接双 Espressif ESP32 + Arduino Uno）并支持桌面安全控制台，我们用只读命令核验了全部底层总线：

```bash
arecord -l
ls -l /dev/spidev* /dev/i2c-5 /dev/ttyS1
lsusb
```

板端真实输出确认了以下硬件通道全部就绪：
1. **双路 I2S 音频**：`card 0 (i2s1-voicehat-hifi)` 与 `card 1 (ES8326 HiFi-0)`
2. **SPI / I2C / UART 总线**：`/dev/spidev1.0`、`/dev/spidev1.1`、`/dev/i2c-5`、`/dev/ttyS1`（恰好与 `interfaces.json` 的 40-Pin 零冲突设计逐一对应）
3. **USB 设备树**：USB 3.1/2.0 Hub 下挂载 `2 × Espressif USB JTAG/serial` 与 `1 × Arduino Uno Rev3`

为了验证传感器真实响应而不是只看设备文件名，我们直接从空闲的 **ES8326 I2S 麦克风（`plughw:1,0`）** 采集 1 秒原始 `16 kHz S16_LE` 单声道音频：

```bash
arecord -D plughw:1,0 -f S16_LE -r 16000 -c 1 -d 1 -t raw
```

实测完整采集 `16,000` 个采样点（`32,000 bytes`），计算得到 **RMS = `557.93`**、**Peak = `17,042 / 32,767`**，并绘制了时域波形图归档至 `docs/evidence/stage1/02_sensor_mic_i2s.png`。

---

## 四、首次板端 BPU AI 实战：YOLO11n 目标检测

D-Robotics RDK OS 3.5.0 在 `/app/pydev_demo/` 目录下内置了丰富的 BPU 示例。这里必须提醒一个**新手高频踩坑点**：

> **避坑记录**：在 `02_detection_sample/02_ultralytics_yolo11/` 目录下，示例脚本叫 **`ultralytics_yolo11.py`**，而不是网上老教程里写的 `ultralytics_yolo11_detect.py`；运行前先 `ls -la` 确认文件名和参数名最稳妥。

我们直接调用 RDK X5 10 TOPS BPU 运行量化后的 **YOLO11n (`yolo11n_detect_bayese_640x640_nv12.bin`)**：

```bash
cd /app/pydev_demo/02_detection_sample/02_ultralytics_yolo11
python3 ./ultralytics_yolo11.py \
  --model-path ./yolo11n_detect_bayese_640x640_nv12.bin \
  --test-img ./kite.jpg \
  --img-save-path /tmp/aura_stage1_yolo11.jpg
```

从真实终端日志（`yolo11_bpu_run.log`）可以看到完整的 BPU 硬件调度链路：
- **BPU 平台与版本**：`[BPU_PLAT]BPU Platform Version(1.3.6)! soc info(x5)`
- **推理运行时**：`[HBRT] version = 3.15.55.0` · `[DNN] Runtime version = 1.24.5_(3.15.55 HBRT)` · `[HorizonRT] model builder = 1.24.3`
- **输入张量**：`images -> shape: [1, 3, 640, 640], dtype: NV12`
- **调度核心**：`bpu_cores: [0], deviceId: 0`
- **输出 6 个多尺度检测头张量**：`[1,20,20,64] / [1,20,20,80]`、`[1,40,40,64] / [1,40,40,80]`、`[1,80,80,64] / [1,80,80,80]`（`F32`）

推理输出图准确框出了画面中的多个 `person`（置信度 `0.77`、`0.76`、`0.65`、`0.32`）和 `kite`（`0.79`、`0.69`、`0.57`、`0.52`、`0.51`、`0.46`），彻底确认了 RDK X5 的 BPU 推理链路在当前镜像上开箱即用。

---

## 五、开源与参考资料

所有 Stage 1 实拍照片、原始日志及自动化检测代码均已公开：
- **AURA-X5 仓库**：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)
- **Stage 1 完整证据目录**：[docs/STAGE1_IGNITE.md](https://github.com/147qaz258-ead/AURA-X5/blob/main/docs/STAGE1_IGNITE.md)
- **官方赛事仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **RDK 官方文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)

`#D-Robotics` `#RDKChallenge` `#RDKX5` `#YOLO11` `#BPU` `#EdgeAI` `#嵌入式开发`
