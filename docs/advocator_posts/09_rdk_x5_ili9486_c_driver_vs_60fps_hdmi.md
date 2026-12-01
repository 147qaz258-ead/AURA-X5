# D-Robotics RDK X5 副屏交互的双重演进：`/dev/mem` 寄存器级 C 驱动 3.5 寸屏 vs 零依赖 60 FPS HDMI Web 终端

![封面图：RDK X5 3.5寸 SPI 寄存器级 C 驱动 vs 零依赖 60 FPS HDMI Web UI](./covers/cover_09_c_driver_vs_60fps_hdmi.jpg)

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 嵌入式显示与人机交互工程复盘（第 9 篇）。  
> - 官方赛事仓库：[D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - D-Robotics 开发者文档：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)  
> - AURA-X5 开源代码仓库：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

> **配图建议（发布平台上传时直接选用）：**  
> 1. 16:9 专属封面图：`aura_x5/docs/advocator_posts/covers/cover_09_c_driver_vs_60fps_hdmi.jpg`

---

## 一、桌面 AI 终端的“副屏”为什么不能凑合？

在 **AURA-X5** 项目里，副屏承担着“不打断主屏工作流、展示 BPU 推理状态、让用户确认主动建议”的核心交互任务。我们在 **D-Robotics RDK X5** 上先后打磨了两代截然不同的显示方案，今天把底层代码细节和演进取舍完整摊开分享给社区。

---

## 二、一代方案：3.5 寸 MPI3501（ILI9486 + XPT2046）与 `/dev/mem` 寄存器级 C 加速

市面常见树莓派接口 3.5 寸 480×320 屏（ILI9486）内部靠 `74HC4094 / 74HC4040` 移位寄存器把 16-bit 串行数据转成并口。直接在 Python 里用 `Hobot.GPIO.output()` 逐位翻转引脚，刷一帧 `480 × 320 = 153,600` 像素（每像素 16 个 SCLK 脉冲，近 250 万次系统调用）会慢到以秒计。

为了在 RDK X5 上把这块小屏推到流畅可用，我们在 `firmware/ili9486_fast.c` 与 `firmware/ili9486_spi.py` 中做了**两级硬核优化**：

### 1. 直接 `mmap("/dev/mem")` 操纵 RDK X5 LSIO GPIO 寄存器
通过实测定位到 RDK X5 LSIO GPIO 控制器基址 **`0x34120000`**（base=379，数据寄存器 `SWPORTA_DR` 偏移 `0x00`），映射出 `BOARD 19/23/24/18` 对应的精确位偏移：
- `BIT_CS (sysfs 394) = 1U << 15`
- `BIT_SCLK (sysfs 395) = 1U << 16`
- `BIT_MOSI (sysfs 398) = 1U << 19`
- `BIT_DC (sysfs 402) = 1U << 23`

编译为共享库 `ili9486_fast.so` 后，Python 将图像转成紧致小端 `RGB565` 数组（`astype("<u2")`），指针直传 C 函数 `push_rgb565_gpio()`，靠 8 条内联 `nop` 控制 `~30–50 ns` 脉宽满足移位寄存器锁存时序，彻底甩开 Python sysfs/GPIO 调用开销。

### 2. 脏矩形局部刷新（Dirty-Region Partial Refresh）
在 `firmware/display_ui.py` 中，我们将 480×320 界面拆分为 `AGENT`（建议审批）、`HOME`（动态双眼表情页）、`SENSORS`（总线遥测页）三大页签。PC 端推来新建议时，只更新 `CARD_REGION = (16, 54, 464, 230)` 区域（`ili9486_spi.py` 的 `push_rgb888(img, region=CARD_REGION)`），只重绘卡片像素，大幅压低 SPI 刷新耗时与 CPU 占用。

对应的 XPT2046 四线电阻触摸也针对横屏（`ILI9486 MADCTL=0x28`）完成了 X/Y 互换与 X 轴反向映射，配合 `z_threshold=60` 过滤悬空噪点。

---

## 三、二代演进：V2 零外部依赖 60 FPS HDMI Web UI（释放 100% 40-Pin 排针）

做完 V1 之后，我们又反思了一个实际问题：**2×13 排针的 SPI 屏直接吃掉了 RDK X5 前 26 根 GPIO 引脚**，导致外接杜邦线和扩展调试极其拥挤；而 RDK X5 原生自带标准 HDMI 输出和强劲的桌面渲染能力！

于是我们推出了 **V2 HDMI 免焊方案**（`firmware/hdmi_server.py` + `ui_web/index.html`）：
1. **40-Pin 排针 100% 彻底释放**：EC11 编码器、Kill-Switch、DPDT 隐私开关、HLK-LD2410C 毫米波雷达和 I2C 传感器全部无需任何转接板即可插满 40-Pin 排针。
2. **零外部网络 CDN 依赖的 253 行离线单文件 UI**：`ui_web/index.html` 不引用任何外网 CSS/JS 库（单元测试 `test_hdmi_v2_ui_offline_self_contained` 强制断言源码内不含 `https://` 或 `http://`），断网环境下 100% 秒开。
3. **60 FPS Canvas 呼吸光环 + 毫秒级状态联动**：通过 `requestAnimationFrame` 绘制双目拟人表情与脉冲光环（待机蓝、待批琥珀黄、已批准绿、拒绝/急停红），WebSocket `8765` 一收到 ROS 2 `/aura/ui_state` 变更立即无刷新同步卡片，同时支持键盘 `Enter / Esc` 与实体 EC11 旋钮无缝协同。

```bash
# RDK X5 本地一键启动 60 FPS 控制台界面
chromium-browser --kiosk --app=http://127.0.0.1:8080
```

---

## 四、选型建议：做 RDK X5 桌面终端该用哪块屏？

- 如果你的产品追求**极小体积一体化桌面摆件**且愿意自己焊定制载板：**选 V1（`ili9486_fast.c` + 3.5" SPI 触控）**；
- 如果你追求**快速开源复刻、丝滑 60 FPS 动效、或需要把全部 GPIO 留给机器人执行器/雷达**：**无脑选 V2（HDMI Kiosk Web UI）**。

两套驱动与 UI 代码已全部以 MIT 协议开源，欢迎在 **RDK 冬季挑战赛** 中直接复用：
- **官方赛事仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)
- **AURA-X5 开源代码仓库**：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

`#D-Robotics` `#RDKChallenge` `#RDKX5` `#嵌入式GUI` `#Linux驱动` `#HDMI` `#开源硬件`
