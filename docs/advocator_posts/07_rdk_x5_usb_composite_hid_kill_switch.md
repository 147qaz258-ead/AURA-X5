# 一根 Type-C 线搞定网络与硬件键鼠：D-Robotics RDK X5 USB-C Composite Gadget 与 Kill-Switch 安全门控实战

![封面图：RDK X5 单线 USB-C Composite Gadget 与硬件 Kill-Switch 安全门控](./covers/cover_07_usbc_hid_kill_switch.jpg)

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 嵌入式系统与安全工程实战（第 7 篇）。  
> - 官方赛事仓库：[D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - D-Robotics 开发者文档：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)  
> - AURA-X5 开源仓库：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

> **配图建议（发布平台上传时直接选用）：**  
> 1. 16:9 专属封面图：`aura_x5/docs/advocator_posts/covers/cover_07_usbc_hid_kill_switch.jpg`

---

## 一、为什么桌面 Agent 需要“硬件键鼠”和“硬件急停”？

如果你写过 Windows 自动化脚本（如 `pyautogui` 或纯软件 `SendInput`），一定踩过这两个坑：
1. **权限墙拦截**：遇到管理员权限窗口、UAC 弹窗或某些全屏工程软件时，低权限进程发出的软件模拟键鼠直接失效；
2. **卡键与失控风险**：一旦大模型输出异常或者快捷键宏跑飞，软件层没有一个完全脱离宿主机 OS 调度的物理急停按钮。

利用 **D-Robotics RDK X5** 板载的 **USB 2.0 Type-C OTG 接口**，我们可以把整块开发板变成宿主机眼里一根既能高速传图、又是**标准免驱 USB 键盘 + 鼠标**的“外置安全协处理器”。

---

## 二、Linux `libcomposite` 一线三用配置拆解

在 `aura_x5/firmware/usb_gadget_setup.sh` 中，我们通过 Linux 内核 ConfigFS（`/sys/kernel/config/usb_gadget/aura_x5`）把单一 OTG 端口复用为 **USB Composite Gadget**（`idVendor=0x1d6b`, `idProduct=0x0104`），在一个配置 `configs/c.1` 下挂载了三个功能设备：

1. **`functions/ecm.usb0`（CDC ECM 虚拟网卡）**  
   绑定固定局域网点对点子网 `10.55.0.1/24`（RDK X5）↔ `10.55.0.2/24`（宿主机），免除路由器抖动，WebSocket `8765` 与桌面变化流直接走有线 USB 通道。
2. **`functions/hid.usb0`（`/dev/hidg0`：8 字节标准 Boot 键盘）**  
   `protocol=1, subclass=1, report_length=8`，写入标准 62 字节 USB HID 键盘描述符。对应的 Python 报文构造器（`firmware/hid_actions.py`）可直接生成硬件按键码，例如 `Ctrl+S`（`[0x01, 0x00, 0x16, 0, 0, 0, 0, 0]`）或 `Win+L`（`[0x08, 0x00, 0x0F, 0, 0, 0, 0, 0]`）。
3. **`functions/hid.usb1`（`/dev/hidg1`：4 字节标准 Boot 相对鼠标）**  
   `protocol=2, subclass=1, report_length=4`，写入 50 字节三键滚轮相对鼠标描述符。

> **一线排坑要点**：必须使用带完整 D+/D- 数据线的 Type-C 线接入 RDK X5 的 OTG 端口，并检查 `/sys/class/udc` 非空后再绑定；纯充电线会导致 `No UDC controller found`。

---

## 三、绝不信任软件 API：`SafetyGatedAgentCore` 状态机

在 RDK 冬季挑战赛的 `awards.md` 公平与安全准则里明确规定：**存在危险执行动作但缺乏记录在案的安全防护机制，将直接丧失评审资格。**

既然 `/dev/hidg0` 能向电脑发出系统级硬件按键，我们就必须保证：**没有任何远程接口、LLM 幻觉或恶意网络包能跳过人手确认直接敲键盘。**

在 `aura_x5/firmware/agent_core.py` 中，`SafetyGatedAgentCore` 强制执行三道铁律：

### 1. 授权来源白名单（拒绝一切软件 API）
```python
def approve_current(self, physical_source: str) -> Optional[ActionProposal]:
    if physical_source not in ("ec11_press", "xpt2046_touch", "hdmi_local_confirm"):
        raise PermissionError(f"Invalid approval source: {physical_source}")
    if self.kill_latched:
        raise RuntimeError("Kill-Switch latched; clear latch before approving new actions.")
```
在自动化单元测试 `test_safety_gated_hid_approval_and_kill_switch` 中，模拟传入 `"remote_api"` 会立即抛出 `PermissionError`，零字节写入 `/dev/hidg0`。

### 2. 硬件 Kill-Switch 急停锁存与“零卡键”释放
按下 `GPIO Pin 7` 急停按钮触发 `trigger_kill_switch()` 时：
- 立刻把 `self.kill_latched` 置为 `True`（锁定后除非人工显式复位，否则禁止后续任何批准）；
- 将所有 `PENDING_APPROVAL` 与 `APPROVED` 提案标记为 `ABORTED_BY_KILL_SWITCH`；
- **最关键的一步**：立即向 `/dev/hidg0` 写入 8 字节全零报告 `b"\x00" * 8`——同时在 `_execute_hid_actions` 循环**每一个报文前**再次检查 `self.kill_latched`，保证哪怕在宏序列执行到一半时拍下急停，也绝不会让 `Ctrl` 或 `Win` 修饰键一直卡在按下状态。

### 3. 显式人工复位服务
在 ROS 2 层（`safety_gate_node.py`），我们专门暴露了 `/aura/reset_kill_latch`（`std_srvs/srv/Trigger`）服务——只有操作员确认桌面状态安全后手动调用，才允许解除急停锁存。

---

## 四、代码与硬件验证

以上全部脚本、HID 报文库与安全状态机均已通过 `verification/test_aura_x5.py` 自动化校验：
- **官方赛事仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)
- **AURA-X5 开源代码仓库**：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

`#D-Robotics` `#RDKChallenge` `#RDKX5` `#USBGadget` `#HID` `#嵌入式安全` `#Linux内核`
