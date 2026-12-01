# 20 分钟 12 FPS 零丢帧：面向 D-Robotics RDK X5 边缘视觉协同的实时桌面采集与环形缓冲工程实录

![封面图：12 FPS 零丢帧桌面屏幕采集与 10 帧环形缓冲管线](./covers/cover_05_12fps_ring_buffer.jpg)

> 本文为 **D-Robotics（地瓜机器人）Robotics Dream Keeper Challenge — 2026 Winter** 工程实践第 5 篇。  
> - 官方赛事仓库：[D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)  
> - D-Robotics 开发者文档：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)  
> - AURA-X5 开源代码仓库：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

> **配图建议（发布平台上传时直接选用）：**  
> 1. 16:9 专属封面图：`aura_x5/docs/advocator_posts/covers/cover_05_12fps_ring_buffer.jpg`

---

## 一、为什么边缘视觉协作者的“前端采集”比想象中难？

在 **AURA-X5**（基于 **D-Robotics RDK X5** 的桌面具身主动式 AI 协作者）架构里，宿主机负责观察桌面变化并把**真正发生语义改变的有效帧**喂给 RDK X5 的 10 TOPS BPU。看似只是“定时截个屏”，但跑进真实工业环境会立刻遇到四个痛点：

1. **静态画面空转**：用户看文档发呆 10 分钟，如果无脑每秒推 12 帧去 RDK X5，USB-C / Wi-Fi 带宽和 BPU 算力全被浪费在重复画面上；
2. **内存爆炸**：在双屏高分桌面下，`rgb24` 原始帧单张动辄十几 MB，如果在可用内存紧张的开发机上留存全量帧，很快触发系统换页卡顿；
3. **停机幽灵帧**：用户点击“停止观察”后，上游 FFmpeg 管道里残余的回调帧如果继续落盘或触发推理，属于严重的隐私与状态一致性缺陷；
4. **选帧算法与原始帧脱钩**：很多变化检测管线只返回降采样的缩略图或评分日志，拿不到高清晰度的原始帧 Buffer 送给后端 BPU OCR。

---

## 二、零补丁复用上游 + 10 帧环形缓冲设计

在工程实现上，我们没有推翻重造 FFmpeg 抓屏器，而是在 `packages/see-now-frame-adapter/src/adapter.js` 里只复用了上游成熟的 `spawnFrames`（Windows `ddagrab` / `gdigrab`）与 `createPipeline`（HSV 变化评分与关键帧挑选），并在不改上游任何一行源码的前提下，解决了原始帧 Buffer 提取与低内存约束。

### 关键发现：`cutFutureDelay` 只需极小环形缓冲
上游 `pipeline.keep()` 在**下一帧到达时**就会把选中的条目写入 `pipeline.log`（延迟只有 0.5–1 帧）。因此我们只需维护一个 **默认 `ringSize = 10` 的环形缓冲区**（按 `t` 保留两位小数精确索引，超限即弹出最旧帧）：

```javascript
function remember(entry) {
  const key = +entry.t.toFixed(2);
  ring.set(key, entry);
  order.push(key);
  while (order.length > ringSize) ring.delete(order.shift());
}
```

当 `pipeline.log` 出现新选中条目时，立刻在 `ring` 中通过时间戳回溯出完整的 `{ frameId, t, wall, score, via, buf }`：
- 仅占用约 **41 MB** 内存（按 `1920×720 rgb24 × 10 帧`计算；即使升级到 `2560×1440` + `ringSize = 6` 也仅 **67 MB**），实测在仅剩 **0.4 GB** 可用内存的极限测试机上依然稳定不换页；
- 每次调用后立即 `pipeline.take()` 排空已封箱的 Storyboard，防止内存随运行时长线性泄漏。

### 停机安全栅栏（Stop Fence）
为了彻底杜绝“停止观察后还在吐帧”，`onFrame` 中用双状态变量 `stopped` 与 `exitedAt` 严格切分**管道残帧（`framesInFlight`）**和**进程退出后幽灵帧（`framesAfterStop`）**，确保后者严格等于 `0`。

同时，Python 伴侣端（`host/pc_daemon.py`）也提供了轻量级的 `ScreenChangeDetector`：以灰度绝对差 `> 12` 的归一化变化率 `diff_ratio` 过滤微弱抖动，并为每一帧计算全局唯一的 `frame-000001` 编号与 **SHA-256 摘要**，作为后续物理审批与审计日志的证据锚点。

---

## 三、20 分钟连续 12 FPS 真实压力测试数据

在正式对接 RDK X5 之前，我们对这套采集管线跑了一轮 **20 分钟（1200 秒）连续无间断实测**（原始指标归档于 `artifacts/m1/long20/metrics.json` 与 `docs/reports/M1_acceptance.md`）：

| 测试指标 | 工程验收目标 | 20 分钟实测结果 |
|---|---:|---:|
| 目标 / 稳态实测帧率 | `12.00 FPS` | **`12.00 FPS`**（稳态 `1197.4 s` / `14,370` 帧） |
| 总运行时长与总帧数 | `20 分钟` | **`1200.1 s`**，实收 `14,394` 帧 |
| 丢帧率 (`dropRate`) | `< 2%` | **`0.00%`**（`droppedFrames = 0`） |
| 平均帧间隔 (`avgGapMs`) | `~83.3 ms` | **`83.3 ms`**（最大单次抖动 `214 ms`，随即补齐） |
| 选中关键帧 Buffer 完整率 | `100%` | **`76 / 76`**（`buffersMissing = 0`） |
| 停止观察到进程退出延迟 | `≤ 1,000 ms` | **`26 ms`** |
| 停机后新增帧 (`framesAfterStop`) | `0` | **`0`** |

在场景自动化测试中：静态桌面 20 秒误触发率为 `0`（仅产出 1 个 `score=0` 的 `via=floor` 心跳兜底帧）。

---

## 四、给 RDK X5 端边协同开发者的经验总结

1. **边缘端（RDK X5）越珍贵，宿主机前置滤波就越值钱**：把静态桌面、光标闪烁在 PC 端用极低 CPU 成本滤掉，只把真正有变化的 `FrameEvent` + `SHA-256` 推过 USB-C / WebSocket，可以让 RDK X5 的 10 TOPS BPU 专注做高价值视觉理解。
2. **用实测代替估算**：内存受限主机上 10 帧环形缓冲比全量落盘省下几个数量级 I/O，而 26 ms 停机栅栏是硬件隐私设计在软件侧的延伸。

欢迎访问官方赛事主页和我们的开源仓库获取完整代码与测试数据：
- **官方赛事仓库**：[https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter](https://github.com/D-Robotics/Robotics-Dream-Keeper-Challenge-Winter)
- **D-Robotics 开发者文档**：[https://developer.d-robotics.cc/en/documentation](https://developer.d-robotics.cc/en/documentation)
- **AURA-X5 开源代码仓库**：[https://github.com/147qaz258-ead/AURA-X5](https://github.com/147qaz258-ead/AURA-X5)

`#D-Robotics` `#RDKChallenge` `#RDKX5` `#EdgeAI` `#计算机视觉` `#FFmpeg` `#系统工程`
