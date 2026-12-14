# 插上摄像头却找不到 `/dev/video0`？我在 D-Robotics RDK X5 上跑通 USB-UART 实时图像流

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 的嵌入式视觉接入实践（第 10 篇）。
> - 官方赛事仓库：[D-Robotics Robotics Dream Keeper Challenge — Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
> - D-Robotics 开发者文档：[RDK Documentation](https://developer.d-robotics.cc/en/documentation)
> - AURA-X5 项目源码：[AURA-X5](https://github.com/147qaz258-ead/AURA-X5)
> - 摄像头模块资料：[Yahboom ESP32-Lite 学习资料](https://www.yahboom.net/study/ESP32-Lite/20276)

---

## 开场：摄像头插上了，Linux 却说“没有摄像头”

把摄像头接到 Linux 开发板上，很多人的第一反应是：

```bash
ls /dev/video*
```

如果没有看到 `/dev/video0`，通常就会开始怀疑驱动、内核配置，甚至准备重新编译内核。

但在 **D-Robotics RDK X5** 上接入亚博 YB-MEV04 摄像头时，我遇到的情况完全不同：

- USB 设备已经枚举；
- 系统也识别出了串口设备；
- 串口里持续有数据；
- 但系统始终没有生成 `/dev/video0`。

最后发现，问题不是“Linux 没认出摄像头”，而是我一开始就把它当成了另一类设备。

**这块摄像头并不是通过 UVC 协议向 Linux 提供视频设备节点，而是由 ESP32-S3 获取图像，再通过 CH341 USB-UART 把 JPEG 数据发送给主机。**

换句话说：我们要接收的不是一个 V4L2 视频设备，而是一条需要自己解析的串口图像数据流。

这也是本文真正想讲的事情：**当摄像头不提供 `/dev/video0` 时，如何从 USB 设备枚举、串口协议解析，一直走到浏览器实时显示？**

## 一、先搞清楚：USB 摄像头不等于 UVC 摄像头

先看这次实际使用的硬件链路：

```text
YB-MEV04 摄像头模组
  ├─ GC2145 图像传感器
  └─ ESP32-S3 负责图像采集与 JPEG 数据输出
          │
          ▼
      CH341 USB-UART
          │ USB
          ▼
      D-Robotics RDK X5
          │
          ├─ /dev/ttyUSB0
          │
          ▼
      WHCM 串口帧解析
          │
          ▼
      JPEG 图像帧
          │
          ├─ HTTP Snapshot
          └─ HTTP MJPEG Stream
```

这里有一个容易混淆的概念：

- **UVC 摄像头**：USB 视频类设备，通常由 Linux 的 UVC 驱动接入 V4L2，系统可能生成 `/dev/video0`。
- **USB-UART 摄像头**：USB 端枚举出来的是串口桥接芯片，Linux 看到的是 `/dev/ttyUSB0`；图像只是串口上传输的数据，需要应用程序自行解析。

USB 只是物理连接和总线，并不意味着设备一定使用 USB Video Class。

在本次设备上，USB 侧识别到的是 CH341 USB-UART，设备标识为 `1a86:7522`。因此，检查重点应该从 `/dev/video*` 转向 USB 枚举和串口设备：

```bash
# 查看 USB 设备
lsusb

# 查看串口设备
ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null

# 查看 V4L2 视频设备
ls -l /dev/video* 2>/dev/null
```

本次实际接入的结果是：串口设备存在，视频节点不存在。这与当前摄像头的传输方式一致，并不代表图像传感器一定没有工作。

> **硬件与固件前提：** 本文记录的是我们这块 YB-MEV04 在有线 UART JPEG 固件模式下的接入过程。摄像头模块的不同固件模式可能采用不同的数据输出方式，不能把本文的 WHCM 串口协议直接套用到所有同型号设备或出厂固件上。更换固件前，必须先确认当前输出接口和协议。

## 二、真正的难点：串口收到的是字节流，不是完整图片

确认串口存在后，下一步是读取数据。

本次使用的通信参数为：

| 参数 | 实际配置 |
|---|---|
| USB 串口设备 | `/dev/ttyUSB0` |
| USB 转串口芯片 | CH341（`1a86:7522`） |
| 波特率 | `460800` |
| 数据格式 | 8N1 |
| 流控 | 无 |
| 数据内容 | WHCM 封装的 JPEG 帧 |
| 发送方式 | 摄像头固件主动推送，不需要主机逐帧请求 |

这里最容易犯的错误，是把一次 `serial.read()` 当成一张图片。

串口是连续字节流。一次读取可能只拿到半个协议头，也可能拿到一帧的一部分，甚至一次读取里包含多帧。**读取边界不等于图像帧边界。**

所以我们需要先弄清楚摄像头固件发送的帧格式。

### 1. WHCM 帧结构

本次固件使用的帧格式如下：

| 字段 | 长度 | 含义 |
|---|---:|---|
| Magic | 4 bytes | 固定为 ASCII `WHCM` |
| Length | 4 bytes | JPEG 负载长度，uint32，小端序 |
| Checksum | 2 bytes | JPEG 负载的 Fletcher-251 校验值，小端序 |
| Payload | Length bytes | JPEG 图像数据 |

协议头固定为 10 字节。当前接收端把有效负载长度限制在 500～60000 字节，避免错误长度让解析器一直等待一个不可能到达的超大数据包。

### 2. Fletcher-251 校验

只找到 `WHCM` 并不够。串口传输中如果发生错位或数据损坏，直接把后面的字节当 JPEG 解码，很容易得到空图或损坏图像。

因此，接收端还要按固件约定计算校验值：

```python
def whcm_checksum(data: bytes) -> int:
    s1 = 0x1234
    s2 = 0

    for b in data:
        s1 = (s1 + b) % 251
        s2 = (s2 + s1) % 251

    return ((s2 & 0xFF) << 8) | (s1 & 0xFF)
```

这里使用的是项目固件对应的 Fletcher-251 变体：

- `s1` 初始值为 `0x1234`；
- `s2` 初始值为 `0`；
- 每一步都以 251 为模数；
- 最终把两个 8 位结果组合成 16 位校验值。

注意：不要直接拿网上常见的 Fletcher-16 实现替换。即使算法名字相似，初始值、模数和字节组合方式不一致，也会导致整帧校验失败。

### 3. 解析器必须处理分包、粘包和错位

核心逻辑不是“读够 10 字节，然后读一张 JPEG”，而是维护一个持续增长的缓冲区：

```python
import struct


def extract_whcm_frames(buf: bytearray) -> list[bytes]:
    frames = []

    while True:
        idx = buf.find(b"WHCM")

        if idx < 0:
            # Magic 可能刚好被拆在两次串口读取之间，
            # 所以保留末尾 3 个字节等待下一次拼接。
            if len(buf) > 3:
                del buf[:-3]
            break

        if idx > 0:
            # 丢弃帧头之前的无效数据。
            del buf[:idx]

        if len(buf) < 10:
            # 协议头还没收完整，等待下一次读取。
            break

        length, expected_checksum = struct.unpack_from("<IH", buf, 4)

        if length < 500 or length > 60000:
            # 长度异常，向后移动，重新寻找帧头。
            del buf[:4]
            continue

        total = 10 + length

        if len(buf) < total:
            # 当前帧还没接收完整，不能提前消费。
            break

        payload = bytes(buf[10:total])
        del buf[:total]

        if (
            payload[:2] == b"\xff\xd8"
            and whcm_checksum(payload) == expected_checksum
        ):
            frames.append(payload)

    return frames
```

这段代码解决了四个问题：

1. **帧头错位**：缓冲区前面有无效字节时，先找到 `WHCM` 再开始解析。
2. **帧头跨读取边界**：找不到完整 Magic 时保留末尾 3 字节。
3. **协议头或 JPEG 尚未收完整**：保留缓冲区，等待后续串口数据。
4. **长度或校验异常**：不把错误数据交给 JPEG 解码器。

还有一个细节：解析器不是每收到一个串口 chunk 就只返回一帧，而是循环提取当前缓冲区里所有完整帧。这样即使一次读取跨过了多帧，也不会只处理第一帧。

## 三、另一个真实坑：串口打开成功，为什么摄像头只出几帧？

协议解析跑通后，我们又遇到一个很容易误判的问题：

**串口能够打开，前几帧也能正常收到，但过一会儿视频流就停止了。**

最开始很容易怀疑波特率、缓冲区或 JPEG 解析器。但进一步检查后，问题出在串口控制线上。

在 ESP32-S3 摄像头板上，USB-UART 的 DTR/RTS 控制线与 ESP32 的 EN/IO0 启动控制有关。pyserial 打开串口时会处理 DTR/RTS；如果这两根线保持在不合适的电平，就可能把 ESP32 留在复位或下载模式，导致图像流停止。

我们在后续集成的 `CameraManager` 中显式处理了这两个信号：

```python
ser = serial.Serial(dev, self.baud, timeout=0.2)

# 打开串口后立即让 DTR / RTS 保持释放状态
ser.dtr = False
ser.rts = False
```

这不是一个可以忽略的小细节：**串口设备节点存在，只能说明 USB-UART 被枚举；串口能打开，也不代表摄像头主控已经处于正常采集状态。**

如果你遇到“刚开始有图，随后停止”的现象，除了检查数据解析，也要检查串口控制线是否影响了 ESP32 的启动状态。

## 四、从串口字节流到浏览器画面

拿到 JPEG 帧之后，才进入图像服务层。

我们没有强行把这条串口数据流伪装成 V4L2 设备，而是先保留 JPEG 帧，再用一个轻量 HTTP 服务向外提供图像。

### 1. 后台线程持续接收

`CameraManager` 使用后台线程读取串口：

```python
chunk = ser.read(16384)

if chunk:
    buf.extend(chunk)

    if len(buf) > 262144:
        del buf[:-131072]

    frames = extract_whcm_frames(buf)
```

这里有两个设计点：

- 串口读取与图像处理分离，避免浏览器请求阻塞串口接收。
- 缓冲区设置上限，避免异常数据流让内存无限增长。

每次解析出完整帧后，接收线程更新最新 JPEG、帧序号和采集时间。其他模块通过线程锁读取最新帧，不需要各自再打开一次串口。

### 2. HTTP 提供三种访问方式

早期独立接收程序 `aura_x5/firmware/yb_cam_stream.py` 提供了四个主要接口：

| 接口 | 用途 |
|---|---|
| `GET /` | 浏览器查看页面 |
| `GET /snapshot.jpg` | 获取最新单帧 JPEG |
| `GET /stream` | 获取连续 MJPEG 图像流 |
| `GET /status` | 获取串口与帧状态 |

启动方式：

```bash
python3 yb_cam_stream.py \
  --port /dev/ttyUSB0 \
  --baud 460800 \
  --http-port 8088
```

然后在同一局域网的浏览器中打开：

```text
http://<RDK-X5-IP>:8088/
```

如果只想确认有没有拿到图片，可以先检查状态，再抓一张快照：

```bash
curl http://127.0.0.1:8088/status
curl -o /tmp/camera.jpg http://127.0.0.1:8088/snapshot.jpg
```

### 3. 为什么选择 MJPEG？

当前摄像头固件输出的本来就是 JPEG 帧。对这个场景来说，MJPEG 可以直接复用这些帧，不需要再引入一套视频编码器。

HTTP 响应使用：

```text
Content-Type: multipart/x-mixed-replace; boundary=frame
```

服务端在有新 JPEG 帧时发送一个 multipart part，浏览器就能持续刷新画面。

这条路线的优点是实现简单、调试直观，而且可以分别验证：

- 串口有没有收到字节；
- 协议解析有没有产出 JPEG；
- 单帧接口能不能返回图片；
- 连续 MJPEG 流能不能在浏览器显示。

如果某一步失败，就能把问题限制在对应层，而不是把摄像头、串口、解析器和网页混在一起排查。

### 4. 后续如何接入人脸跟随？

独立 HTTP 接收程序跑通后，我们把同一套 WHCM 解帧逻辑集成进 `face_follow/CameraManager`，让它成为摄像头数据的唯一所有者。

后续数据链路变成：

```text
CameraManager
   └─ JPEG Frame
       └─ FaceDetector（YuNet）
           └─ TargetTracker
               └─ FollowController
                   └─ ServoController
```

这里有一个必须遵守的工程原则：**同一个 `/dev/ttyUSB0` 只能有一个实际读取者。**

因此，独立的 `yb-cam.service` 在集成人脸跟随后被停用，避免它与主服务里的 `CameraManager` 同时争用摄像头串口。网页、检测器和跟随控制器都应该消费同一个帧源，而不是每个模块自己打开一次串口。

## 五、实测结果：低帧率，但链路是可观测、可定位的

在摄像头模组正常工作的阶段，我们记录了以下结果：

| 指标 | 实测记录 |
|---|---:|
| 图像分辨率 | 320 × 240 |
| 单帧 JPEG 大小 | 约 3～8 KB |
| RDK X5 集成阶段帧率 | 约 4.67～5.00 FPS |
| 连续运行记录 | 10 分钟、2843 帧 |
| 该轮运行中的串口错误 | 0 |

另外，为了把摄像头模组本身与 RDK X5 主机链路分开验证，我们也在 PC 的 COM 串口上做过一次 60 秒交叉测试：

| 指标 | PC 串口交叉测试 |
|---|---:|
| 接收帧数 | 279 |
| 平均帧率 | 4.65 FPS |
| Fletcher-251 校验 | 100% 通过 |
| 帧间隔 P50 | 206 ms |
| 帧间隔 P95 | 220 ms |
| 最大帧间隔 | 221 ms |

这组数据说明：在当时的硬件连接状态下，摄像头能够持续输出完整 JPEG 帧，串口协议解析也能稳定工作。

需要强调的是，这不是高帧率视频方案。460800 baud 的 UART 带宽有限，320×240、约 5 FPS 更适合低速视觉感知、状态观察和桌面交互原型，不应该包装成实时高清摄像头方案。

下图是摄像头模组在 PC 串口交叉验证阶段抓取的 JPEG 样帧，用于展示协议解析后得到的图像内容；它不是 RDK X5 当前运行状态截图：

![WHCM 串口图像解码样帧，320×240](../evidence/camera/whcm_frame_sample_320x240.jpg)

## 六、排查清单：不同故障应该看不同层

把这次过程整理成一张表，后续遇到类似设备可以按层定位：

| 现象 | 优先检查 | 不要直接做的事 |
|---|---|---|
| 没有 `/dev/video0`，但有 `/dev/ttyUSB0` | 确认 USB 设备类别和固件输出协议 | 不要直接认定缺少 UVC 驱动 |
| `/dev/ttyUSB0` 存在，但没有图像帧 | 波特率、固件是否主动推送、串口是否被其他进程占用 | 不要只反复重启网页 |
| 串口刚打开时有几帧，随后停止 | 检查 DTR/RTS 是否影响 ESP32 EN/IO0 | 不要先把问题归咎于 JPEG 解码 |
| 收到字节，但始终解析不到 WHCM 帧 | 检查 Magic、长度、小端序、分包与校验 | 不要把一次 read() 当成一帧 |
| 固件打印 `ESP_ERR_NOT_FOUND`，帧计数为 0 | 检查摄像头传感器、FPC 排线及模组连接 | 不要继续修改 Linux V4L2 配置 |
| `/status` 显示停止 | 对照 `frames_ok`、`serial_errors`、`rx_bytes` 和最后一帧时间 | 不要只看 HTTP 端口是否能打开 |

### 一个必须公开说明的硬件限制

后续移动摄像头模组时，我们遇到了新的硬件问题：ESP32-S3 固件开始反复报告：

```text
camera: Camera probe failed with error 0x105 (ESP_ERR_NOT_FOUND)
```

此时 `frames_ok=0`，串口没有新的 WHCM 图像帧。

我们把摄像头单独接到 Windows 电脑交叉测试，也出现过同样的传感器探测失败；此前同一套串口链路又曾连续 60 秒接收 279 帧。因此，这个阶段的问题不能再归咎于 RDK X5 的 V4L2、USB 端口或 WHCM 解析器，更符合摄像头传感器与 ESP32-S3 之间预装 FPC/模组接触不稳定的表现。

这部分仍需要通过检查、固定或更换排线/模组完成最终硬件修复。**前面给出的帧率和连续运行数据对应此前成功工作的测试阶段，不代表摄像头在当前接触状态下仍能稳定出图。**

我认为这条记录值得保留：真实硬件开发中，软件链路跑通不等于硬件从此没有问题。把故障边界讲清楚，比把所有失败都写成“驱动问题”更有价值。

## 七、总结：没有视频节点，不代表没有图像

这次接入过程最重要的结论，并不是写了一个 HTTP 视频服务，而是重新认识了 Linux 设备接入的边界：

1. **先识别设备类别，再选择软件栈。** USB-UART 设备不会因为插着摄像头就自动变成 UVC。
2. **串口是字节流，协议解析必须处理分包、粘包和校验。** 不能依赖一次读取的长度。
3. **硬件控制线也会影响软件行为。** DTR/RTS 不只是串口参数，它们可能直接影响 ESP32 的启动状态。
4. **让一个模块拥有串口，让其他模块共享帧。** 这样才能避免多个服务争用同一个设备。
5. **用状态接口把问题分层。** 串口接收、协议解析、JPEG 解码和 HTTP 展示应该可以分别诊断。

如果你正在用 **D-Robotics RDK X5** 接入非 UVC 摄像头，或者手上有通过 UART 输出 JPEG 的视觉模组，不妨先检查它究竟枚举成什么设备，再决定是走 V4L2，还是自己构建一条轻量图像接收链路。

这也是我们在 AURA-X5 上做这次工程实践的收获：**不要先假设硬件应该怎样工作，先把它真实输出的数据弄明白。**

### 相关源码与资料

- **WHCM 独立接收与 HTTP MJPEG 服务**：`aura_x5/firmware/yb_cam_stream.py`
- **集成后的串口摄像头管理器**：`aura_x5/firmware/face_follow/camera_manager.py`
- **自动人脸跟随系统说明**：`aura_x5/docs/FACE_FOLLOW.md`
- **摄像头图像证据**：`aura_x5/docs/evidence/camera/whcm_frame_sample_320x240.jpg`
- **AURA-X5 开源仓库**：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)
- **D-Robotics 冬季挑战赛官方仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)

#D-Robotics #RDKChallenge #RDKX5 #Linux #USB #UART #Python #嵌入式开发 #计算机视觉 #摄像头接入
