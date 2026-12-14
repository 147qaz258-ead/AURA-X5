# 发帖速查表（封面图 + 内文插图 + 标题 + 标签）

> `01_*.md` ~ `11_*.md` 正文均已整理。封面图和内文插图按各篇条目准备；未实际生成的封面会明确标记为“待制作”，不把占位图当成已完成素材。
>
> 发布前请将需要的内文图片上传到对应平台，并在后台填写标题、标签；发布后补充公开链接和真实阅读数据。

---

## 01 — 旗舰开篇
- **文章文件**：`aura_x5/docs/advocator_posts/01_aura_x5_embodied_desktop_agent.md`
- **标题（三选一）**：
  - 知乎向：`2026 年的桌面 AI Agent 为什么让我不敢用？我用 RDK X5 造了一台带物理急停和硬件断电开关的“桌面第二大脑”`
  - CSDN/掘金向：`别再让桌面 AI Agent 裸奔了：用 D-Robotics RDK X5 打造物理级隐私与硬件急停的“桌面第二大脑”（附源码、PCB 与真实踩坑复盘）`
  - B站/创客向：`给电脑装一个物理外挂大脑！RDK X5 + 3D 打印双目终端 + 单线 USB-C 键鼠接管实战（开源可复刻）`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_01_aura_x5_overview.jpg`
- **可选内文拖入插图**：
  - `aura_x5/docs/evidence/stage1/02b_embodied_dual_eye_prototype.jpg`
  - `aura_x5/docs/evidence/stage1/02a_rdk_x5_hardware_bringup.jpg`
  - `aura_x5/docs/evidence/prework/scale-comparison.png`
  - `aura_x5/electronics/pcb_3d_top.png`
- **CSDN 后台标签**：`人工智能`、`机器人`、`嵌入式`、`python`、`ros`

## 02 — 4K OCR 切片实测
- **文章文件**：`aura_x5/docs/advocator_posts/02_4k_desktop_ocr_tiling_experiment_for_rdk_x5.md`
- **标题**：`4K 桌面做中文 OCR 为什么准确率跌到 12%？面向 D-Robotics RDK X5 640×640 BPU 输入的缩放与切片量化实测`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_02_4k_ocr_tiling.jpg`
- **可选内文拖入插图**：`aura_x5/docs/evidence/prework/scale-comparison.png`
- **CSDN 后台标签**：`ocr`、`计算机视觉`、`人工智能`、`边缘计算`、`深度学习`

## 03 — 双路线硬件（0 DRC PCB vs 免焊 HDMI）
- **文章文件**：`aura_x5/docs/advocator_posts/03_kicad_zero_drc_hat_vs_solderless_hdmi.md`
- **标题**：`从 KiCad 0 DRC 报错到免焊 60 FPS HDMI：给 D-Robotics RDK X5 设计桌面具身 AI 终端的双路线硬件实战`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_03_dual_track_hardware.jpg`
- **可选内文拖入插图**：`aura_x5/electronics/pcb_3d_top.png`、`aura_x5/electronics/pcb_preview.png`、`aura_x5/mechanical/cad_preview.png`
- **CSDN 后台标签**：`pcb`、`硬件`、`嵌入式`、`3d打印`、`开源`

## 04 — RDK X5 开箱联网 + 麦克风 + YOLO11n BPU
- **文章文件**：`aura_x5/docs/advocator_posts/04_rdk_x5_bringup_es8326_yolo11_bpu.md`
- **标题**：`RDK X5 开箱、RDK Studio 联网与 10 TOPS BPU（YOLO11n + ES8326 I2S 麦克风）全流程实测实录`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_04_stage1_bringup_yolo11.jpg`
- **可选内文拖入插图**：`01_flash_and_ssh.png`、`02_sensor_mic_i2s.png`、`03_first_ai_yolo11_bpu.png`（在 `aura_x5/docs/evidence/stage1/`）
- **CSDN 后台标签**：`yolo`、`目标检测`、`嵌入式`、`linux`、`人工智能`

## 05 — 20 分钟 12 FPS 零丢帧采集
- **文章文件**：`aura_x5/docs/advocator_posts/05_12fps_zero_drop_ring_buffer_observer.md`
- **标题**：`20 分钟 12 FPS 零丢帧：面向 D-Robotics RDK X5 边缘视觉协同的实时桌面采集与环形缓冲工程实录`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_05_12fps_ring_buffer.jpg`
- **CSDN 后台标签**：`ffmpeg`、`计算机视觉`、`node.js`、`性能优化`、`python`

## 06 — CadQuery 参数化 3D 打印外壳
- **文章文件**：`aura_x5/docs/advocator_posts/06_cadquery_parametric_enclosure_airflow.md`
- **标题**：`用 Python 代码画一台 15° 桌面 AI 终端：CadQuery 2.8.0 参数化外壳、散热风道与 Mesh 封闭性自动化校验`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_06_cadquery_enclosure.jpg`
- **可选内文拖入插图**：`aura_x5/mechanical/cad_preview.png`
- **CSDN 后台标签**：`python`、`3d打印`、`结构设计`、`开源`、`硬件`

## 07 — USB-C Composite HID + Kill-Switch 安全门控
- **文章文件**：`aura_x5/docs/advocator_posts/07_rdk_x5_usb_composite_hid_kill_switch.md`
- **标题**：`一根 Type-C 线搞定网络与硬件键鼠：D-Robotics RDK X5 USB-C Composite Gadget 与 Kill-Switch 安全门控实战`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_07_usbc_hid_kill_switch.jpg`
- **CSDN 后台标签**：`linux`、`usb`、`嵌入式`、`网络安全`、`python`

## 08 — ROS 2 四节点架构与时间同步
- **文章文件**：`aura_x5/docs/advocator_posts/08_ros2_four_nodes_time_sync_rdk_x5.md`
- **标题**：`从裸脚本到机器人总线：在 D-Robotics RDK X5 上构建 ROS 2 四节点架构、多传感器时间同步与 Fail-Fast 基线`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_08_ros2_four_nodes.jpg`
- **CSDN 后台标签**：`ros`、`机器人`、`python`、`嵌入式`、`架构`

## 09 — C 语言寄存器驱动 vs 60 FPS HDMI Web UI
- **文章文件**：`aura_x5/docs/advocator_posts/09_rdk_x5_ili9486_c_driver_vs_60fps_hdmi.md`
- **标题**：`D-Robotics RDK X5 副屏交互的双重演进：/dev/mem 寄存器级 C 驱动 3.5 寸屏 vs 零依赖 60 FPS HDMI Web 终端`
- **封面图**：`aura_x5/docs/advocator_posts/covers/cover_09_c_driver_vs_60fps_hdmi.jpg`
- **CSDN 后台标签**：`c语言`、`linux`、`嵌入式`、`前端`、`开源`

## 10 — USB-UART 摄像头接入 Linux
- **文章文件**：`aura_x5/docs/advocator_posts/10_usb_uart_camera_stream_rdk_x5.md`
- **标题**：`插上摄像头却找不到 /dev/video0？我在 D-Robotics RDK X5 上跑通 USB-UART 实时图像流`
- **封面图**：待制作（建议主视觉：USB 枚举 → /dev/ttyUSB0 → WHCM → JPEG → MJPEG 浏览器）
- **可选内文拖入插图**：`aura_x5/docs/evidence/camera/whcm_frame_sample_320x240.jpg`（PC 串口交叉验证样帧；不要标成 RDK X5 当前实时截图）
- **CSDN 后台标签**：`linux`、`usb`、`uart`、`python`、`嵌入式`、`计算机视觉`

## 11 — 无位置反馈舵机的视觉闭环人脸跟随
- **文章文件**：`aura_x5/docs/advocator_posts/11_visual_servo_face_follow_rdk_x5.md`
- **标题**：`舵机不回传角度，机器人怎么知道该往哪转？我在 D-Robotics RDK X5 上做视觉闭环人脸跟随`
- **封面图**：待制作（建议主视觉：摄像头人脸框 → 中心偏差 → 增量控制 → PWM 舵机 → 新画面反馈）
- **CSDN 后台标签**：`机器人`、`计算机视觉`、`人脸检测`、`视觉伺服`、`PWM`、`OpenCV`、`嵌入式`
