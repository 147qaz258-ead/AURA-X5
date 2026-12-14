# AURA 下一阶段研发进度与实测记录

> 对应需求基线：[AURA_NEXT_STAGE_PRD.md](AURA_NEXT_STAGE_PRD.md)  
> 更新日期：2026-12-14  
> 当前状态：W1 多平台网页对话采集、AI 官方完整导出导入（ChatGPT/DeepSeek/Claude）与 Obsidian Vault 增量连接器已接入；AURA Memory M1/M2 与 W2/M3（Project Graph 与冲突治理）已接入并通过自动化验证。前端 81 项测试、Vite 生产构建、Rust 生产 `sqlcipher` 73 项测试与双二进制检查全部通过。
> 重要说明：Native Host 直连 Ping 成功不等于浏览器扩展到网页内容采集的端到端验收完成。
---

## 1. 当前推进范围

本轮先打通一条完整垂直链路：

真实 ChatGPT 页面 → DOM 结构解析 → 浏览器扩展 → Native Messaging → AURA 本机加密数据库 → 来源证据 → AURA 对话归档 UI。

该链路稳定后，再复用统一 Connector、SourceRecord、Evidence 契约扩展 DeepSeek、Gemini、微信、邮箱、云盘和 Obsidian。

## 2. 已实现的功能

### 2.1 数据层

- 新增 SourceRecord、SourceRecordItem、SourceEvidence 数据模型。
- 新增数据库迁移 0007：来源记录、消息、证据与 FTS5 索引。
- 新增数据库迁移 0008：分批采集暂存表。
- 按 provider + external_id 保持会话稳定身份。
- 按消息 external_id 幂等更新。
- 分批采集必须声明 expected_message_count。
- 最后一批只有在暂存消息数量与声明总数完全一致时才允许提交。
- 更新中的会话先写 staging；旧的完整快照继续可搜索、可查看。
- 新快照完整提交后才替换旧消息、证据和全文索引。
- 删除本地归档会级联删除消息和证据，不会删除源网站对话。

### 2.2 ChatGPT 浏览器扩展

位置：apps/desktop-console/browser-extension/

- Chromium Manifest V3。
- 只匹配 https://chatgpt.com/*。
- 独立 ChatGPT DOM Parser。
- 读取用户消息和助手消息，保留消息顺序及可用的消息 ID。
- 尽量保留代码块、外部链接和图片引用。
- 通过 MutationObserver 监听当前会话新增内容。
- 默认不自动归档。
- 用户可手动收录当前对话。
- 用户可显式开启当前会话的持续增量归档。
- 持续归档开启时先提交当前完整快照，再监听后续消息。
- 识别助手生成状态，生成中不允许手动提交不完整快照。
- 按消息数量和 UTF-8 大小拆分 Native Messaging 批次。
- 每轮采集使用 generation，并声明预期总消息数。
- Popup 提供本地连接测试、当前页面识别、手动归档和持续归档开关。

### 2.3 Native Messaging Host

位置：

- apps/desktop-console/src-tauri/src/native_host.rs
- apps/desktop-console/src-tauri/src/bin/aura-native-host.rs

- 使用 Chrome Native Messaging 4 字节长度前缀协议。
- 只接受安装清单中声明的扩展来源。
- 只处理 ping 和对话归档请求。
- 使用 AURA 当前的 CryptoStore 和 SQLCipher 数据库。
- 使用 AURA 正式数据库迁移，不建立第二套独立记忆数据库。
- 运行时数据库路径由桌面端启动时写入 Native Host 配置。

### 2.4 AURA 桌面归档界面

位置：

- apps/desktop-console/src/components/ChatArchivePanel.tsx
- apps/desktop-console/src/components/chatArchive.css

入口：桌面端顶部「AI 对话归档」。

支持：

- 搜索已归档对话。
- 查看完整消息顺序。
- 区分用户和助手消息。
- 查看采集时间、Parser 版本和消息级证据数量。
- 打开原始会话 URL。
- 删除本地归档。
- 空状态只显示真实空数据，不注入示例会话。

### 2.5 安装与构建

- scripts/install-browser-extension.ps1：复制扩展、安装 Native Host、注册 Chrome / Edge Native Messaging 清单并打开扩展管理页。
- scripts/build-native-host.ps1：构建并复制 Native Host。
- scripts/prepare-desktop-build.ps1：为 Tauri 构建准备 Native Host 和前端资源。
- Tauri bundle 已声明包含浏览器扩展目录和 Native Host 资源。
- Cargo 已指定 aura-desktop-console 为默认运行目标，避免增加第二个二进制后 Tauri 无法选择主程序。

---

## 3. 已完成的自动化与本地集成验证

| 验证项 | 结果 | 证据范围 |
|---|---|---|
| Rust 双二进制 cargo check | PASS | cargo check --bins |
| Rust 全部 Library 测试 | PASS | 55 项；使用 --test-threads=1，避免 Windows SQLCipher VirtualLock 配额造成并行测试干扰 |
| 前端测试 | PASS | 15 个测试文件，62 项测试 |
| React / TypeScript 生产构建 | PASS | npm run build |
| ChatGPT DOM Parser 测试 | PASS | 角色、顺序、消息 ID、代码块、链接、图片引用、通用标题和页面结构异常 |
| ChatArchivePanel 测试 | PASS | 空状态、详情、原始链接、删除确认 |
| Native Host 可执行文件 | PASS | Debug Native Host 已成功链接 |
| Native Host 协议集成 | PASS | 长度前缀、ping、真实 SQLCipher 临时数据库写入 |
| Native Host 安装与真实数据库 Ping | PASS | 已复制到 %LOCALAPPDATA%\\AURA\\bin；Chrome / Edge HKCU 注册表已写入；Native Host 打开 AURA 实际 timeline.db 并返回 protocolVersion=1 |
| 安装扩展副本一致性 | PASS | %LOCALAPPDATA%\\AURA\\browser-extension 与项目源目录关键文件 SHA-256 一致 |
| 分批刷新集成 | PASS | 首次完整写入 → 第二代部分写入仍保留旧快照 → 最后一批提交后替换为新快照 |
| 会话幂等 | PASS | 更新前后 record_id 不变，消息数量不重复增长 |
| JS / JSON / PowerShell 语法 | PASS | 扩展脚本、manifest、Tauri 配置、安装和构建脚本 |
| 扩展 ID | PASS | manifest 公钥计算出的 ID 与 Native Host 安装清单一致 |
### 3.1 尚未通过的验收

**真实登录 ChatGPT 网页 → 浏览器扩展 → Native Host → AURA 归档 UI 的内容采集端到端验收尚未完成。**

本轮已启动 Debug AURA 桌面端，成功生成运行时配置；已执行安装脚本，将 Native Host 和扩展副本安装到 %LOCALAPPDATA%\\AURA，并写入 Chrome / Edge 当前用户 Native Messaging 注册表。已直接运行 Native Host 对 AURA 实际 timeline.db 发起 ping，返回 ok=true、host=com.aura.desktop、protocolVersion=1。扩展源目录与安装副本关键文件 SHA-256 一致。

仍需用户在浏览器扩展弹窗中点击「测试 AURA 本地连接」，以确认浏览器自身能够通过注册表启动 Native Host；随后在真实 ChatGPT 会话页刷新并检查 DOM 解析、消息采集和写入 AURA UI。固定 HTML DOM 测试不能替代该真实网页测试。
### 3.2 Windows Release 构建

Release Native Host 已成功构建并复制到 src-tauri/resources/aura-native-host.exe。

完整 build-windows.ps1 在本轮 300 秒执行窗口内超时；因此不将 NSIS / MSI 安装包标记为已完成或已验收。Debug 桌面端二进制已成功构建。

---

## 4. 真实网页验收步骤

本轮已完成：启动 Debug AURA 并生成 Native Host 运行时配置；执行 install-browser-extension.ps1；安装扩展副本和 Native Host；注册 Chrome / Edge Native Messaging Host；直接 Ping AURA 实际数据库成功。

ChatGPT 完整会话适配仍按原计划单独进行真实网页验收，不能由新增平台的测试代替：

1. 关闭扩展弹窗后重新打开；如果仍提示找不到 Native Host，再完全重启浏览器后重试。
2. 点击「测试 AURA 本地连接」，必须显示本地连接正常。
3. 打开 https://chatgpt.com/ 中一个已有对话并刷新页面。
4. 打开扩展 Popup，检查会话标题和消息数量；不能再显示「当前页面未加载 AURA 适配器」。
5. 点击「收录当前对话」，等待成功回执。
6. 打开 AURA「AI 对话归档」，检查完整消息、代码块、链接、图片引用、消息数量和原始 URL。
7. 在同一会话中开启「持续增量归档」，发送一条新消息，等待完成后检查消息追加且旧消息不重复。
8. 再次手动收录同一会话，确认 record_id 不变、消息数量不重复增长。
9. 删除本地归档，确认 AURA 中记录消失，源网站原始对话仍存在。

以上 9 项全部通过后，才将 AURA-CON-002 / AURA-CON-003 标记为真实网页验收通过。
---

## 5. 下一步开发顺序（2026-12-13 修订）

按六条独立产品研发线推进，而非以 ChatGPT 单站点验收阻塞所有开发：

- 信息感知：按数据源选择结构化接口、页面状态、DOM、下载事件、文件系统、官方导出和 OCR；支持多网页助手、附件及生成文件。
- 个人记忆：统一来源记录、文件本体、知识检索、项目关联与回溯。
- 主动智能：日历、待办、机会雷达、提醒与明确事项自动入历。
- 自主执行：DSH 与其他 Agent Runtime、Capability、受控电脑操作。
- 具身交互：语音、视觉、角色动画、触屏及云台控制。
- 跨端协作：PC 与 RDK X5 同步、离线运行及恢复。

原主计划和 PRD 中的所有产品需求继续有效；每条研发线独立测试，未完成的实机验收不因并行开发而免除。

### 2026-12-13 文件发现开发

浏览器扩展 v0.1.1 新增 download-source.js、download-worker.js、download-popup.js，使用 Chromium Downloads API 监听用户主动授权后的新下载。当前仅保存已完成、来源可识别的下载元数据，可定位原文件；不保存下载签名 URL、查询参数或绝对文件路径，不读取文件本体。默认关闭。

验证：四个相关 JavaScript 文件语法检查通过、manifest 可解析、六项分类断言通过。独立 Edge 临时浏览器配置以受控网页触发真实 35 字节文件下载，Downloads API 记录 1 条 Claude 来源事件。测试环境文件名为随机 ID，未使用实际 Claude 登录页面；原始文件名称及真实 AI 文件来源仍需真实环境验证。生产可选权限流程未实测。文件本体归档、AURA 主库关联及文档知识提取尚未实现。

### 2026-12-13 多平台网页对话适配（v0.2.0）

- 保留原 ChatGPT parser，并新增独立 Claude、DeepSeek、Gemini parser 与 content script。扩展 manifest 为三个站点注册独立页面脚本；popup 显示当前平台、消息数量和内容覆盖说明。
- Native Host 数据库验证扩展为四个平台的精确 HTTPS 域名与会话路径白名单，provider 与 URL 不匹配时拒绝入库。
- 新增显式部分归档提交：ChatGPT、Claude、DeepSeek、Gemini 四个平台的 DOM 结果统一使用 `coverage=visible_window`，数据库以 `capture_status=partial` 保存已加载内容，并纳入搜索与归档详情。完整归档必须提供 `completeSourceVerified=true`，Native Host 拒绝 `*-dom-v1` parser 声称完整；只有经过验证的完整导出/数据源可以标记为 `complete`。部分刷新不会覆盖已有完整导出记录。原有未完成分批暂存仍然隐藏，不会显示为空归档。旧版曾将 ChatGPT DOM 快照标记为完整的记录，会在下一次部分采集时更正为 `partial`。
- 归档面板改为跨平台查询，逐条标明完整/部分状态。四个平台当前的 DOM 采集均按部分内容处理，不会把未验证的历史覆盖声称为完整会话。

验证记录：所有扩展 JavaScript 语法检查通过（9 个文件）；Vitest 完整回归 16 个测试文件、70 项全部通过；`npm run build` 的 TypeScript 检查与 Vite 生产构建通过（1936 个模块）；独立 Edge 临时浏览器加载真实扩展，对 ChatGPT、Claude、DeepSeek、Gemini 四个站点的 content-script 注入、provider 识别、2 条消息解析、visible_window 状态及 query/fragment 清理均通过；`cargo fmt -- --check` 通过；Rust source-record 测试在 `--no-default-features --features dev-sqlite` 配置下 8 项全部通过。该 Rust 测试使用开发 SQLite feature，不代表生产 SQLCipher 打包构建已验证。

网页来源 URL 在归档前统一剥离 query 和 fragment，只保存 HTTPS origin + pathname，避免把临时 token 或跟踪参数带入来源地址；ChatGPT 单元测试以及四个平台的 Edge 注入测试均覆盖该行为。

真实用户账号网页尚未完成验收。公开 DOM 研究记录了 ChatGPT 与 Claude 的长对话虚拟化、Gemini 的历史分页；DeepSeek 的完整历史覆盖尚未验证。因此四个平台当前都只支持明确标记的已加载内容归档，不宣称完整会话导入。下一步需在用户真实登录网页检查 selector、长对话覆盖和附件/代码/图片保留，再优先建设官方导出导入链路。
---

## 6. 状态规则

- 代码已实现：代码存在且通过对应构建。
- 自动化已验证：自动化测试通过。
- 本地集成已验证：真实可执行进程与隔离数据库完成链路测试。
- 真实数据已验证：从用户实际授权的数据源采集并核对原始内容。
- 产品已验收：真实数据、异常路径、恢复、隐私和 UI 体验全部通过。

当前 ChatGPT 连接器状态：代码已实现、自动化已验证、本地集成已验证；真实数据已验证和产品已验收仍待完成。
---

## 7. 2026-12-13 AURA Memory 记忆库第一阶段

### 7.1 本阶段目标

把已有 AI 对话归档从“原始内容存储”扩展为独立、可治理、可检索的个人记忆库。继续使用现有 SQLCipher 主数据库和 SourceRecord，不建立第二套数据库。

### 7.2 已写入代码

- 数据库迁移：`apps/desktop-console/src-tauri/src/migrations/0009_memory_library.sql`。
- 新增 `memories`、`memory_revisions`、`memory_sources` 和独立 `memories_fts`。
- Rust 数据层：记忆列表、详情、创建、编辑、归档、删除、来源关联/解除、版本历史、全文检索。
- 来源关联保存 provider、标题、原始 URL、完整性状态、内容 Hash、消息定位符和摘录。
- 删除 SourceRecord 时，记忆保留来源快照；删除 Memory 不会删除 SourceRecord。
- 编辑通过 expected_revision 做并发版本保护。
- Tauri 命令和 TypeScript API 已接入。
- 桌面端新增「记忆库」入口、列表、详情、搜索筛选、人工新建/编辑、来源选择、版本历史和原始来源跳转。
- 「删除全部本地数据」同步清除记忆表与 FTS 索引。

### 7.3 当前实现边界

- 当前 M1 是人工整理的记忆库基础版，不代表已经实现 AI 自动提炼。
- 当前 M1 数据模型只有 active / archived 生命周期状态与 confidence；独立 review_status、pending_review 候选审核和 AI 提炼属于 M2，不能把可信度当成用户审核。
- 当前检索为 SQLite FTS5 + LIKE 全文/关键词检索，不是 Embedding 向量检索或语义 RAG。
- 当前项目关联使用 project_name 文本，不是完整 Project Graph。
- 当前来源接入以已经归档的对话 SourceRecord 为主；文件本体、邮件、微信等来源需等待对应连接器和文件存储链路。
- 尚未实现自动记忆候选审核队列、跨实体关系图、自动去重合并和 PC/RDK 记忆同步。

### 7.4 M1 验收要求

1. 新建记忆并重启应用后仍可读取。
2. 通过标题、正文、项目名和来源摘录搜索到记忆。
3. 编辑后 revision 递增，历史版本可查看。
4. 旧 revision 提交不得覆盖新 revision。
5. 支持 active / archived 状态筛选。
6. 能关联整段对话或具体消息，并打开原始来源。
7. 删除来源归档后，记忆正文与来源快照仍存在，并明确显示原始记录已不可访问。
8. 删除记忆不删除原始对话。
9. 删除全部本地数据时，记忆数据和 FTS 索引一并清除。
10. 空状态不伪造样例数据。

### 7.5 当前验证状态

- 前端测试：17 个测试文件、74 项全部通过；包括记忆库创建、空状态、消息级来源关联和主导航入口。
- 前端生产构建：`npm run build` 通过，TypeScript 检查通过，Vite 构建 1938 个模块。
- Rust 格式：`cargo fmt -- --check` 通过。
- SQLite 迁移烟测：0001—0009 全部迁移脚本成功执行；必要表数量为 21；Memory FTS5 查询成功；删除来源记录后来源快照保留；`PRAGMA foreign_key_check` 无错误。
- Rust dev-sqlite 自动化测试：61 项全部通过，包含 3 项新增记忆库测试。
- Visual Studio 2022 C++ Build Tools 已安装，`cl.exe`、`link.exe` 可用；生产 SQLCipher 默认配置测试正在单独运行。
- Tauri 桌面端正式构建尚未通过验证，不以 Web 前端构建替代。

### 7.6 下一阶段开发顺序

1. ~~完成 M1 数据库与 UI 自动化验证，修复所有测试和构建问题。~~（已完成，生产 SQLCipher 与 `dev-sqlite` 双配置 65 项通过）
2. ~~开发 M2：从已归档对话生成结构化记忆候选；每条候选保留消息级证据、来源完整性和提取模型/提示词版本。~~（已完成确定性规则引擎版 `m2-rules-v1`）
3. ~~建立待审核队列：确认、编辑后确认、拒绝、合并候选；未经确认的候选不得作为有效记忆提供给 Agent。~~（已完成后端治理接口与桌面端 UI）
4. ~~建立 M3：项目级实体聚合（Project Graph）和冲突检测，再进入 M4 向量检索。~~（已完成 W2 / M3 持久化项目图谱、实体关系、综合时间线与记忆冲突治理）
5. 下一步并行推进：W1 官方导出导入 + Obsidian Vault 增量监听、W4 持久化 Capability Registry + 统一 Agent Adapter，以及 M4/M5 语义检索与 PC/RDK 同步。

---

## 8. 2026-12-13 AURA Memory M2（候选提炼与审核队列）

### 8.1 已写入代码

- 数据库迁移：`apps/desktop-console/src-tauri/src/migrations/0010_memory_m2_review_and_extraction.sql`（`CURRENT_SCHEMA_VERSION = 10`）：
  - 扩展 `memories.status` 支持 `pending_review / active / archived`，新增独立 `review_status`（`user_authored / pending_review / confirmed / rejected`）、`extraction_method`、`extraction_model`、`prompt_version`、`candidate_fingerprint`；
  - `memory_revisions` 新增 `review_status`，并在 `migrations.rs` 迁移期间安全挂起/恢复外键并执行 `PRAGMA foreign_key_check`，完整保留既有 M1 记忆、版本与来源快照。
- 确定性候选提炼与重复检测引擎：`apps/desktop-console/src-tauri/src/memory_extractor.rs`（`deterministic_rules` / `aura-memory-rules` / `m2-rules-v1`）：
  - 从已归档 `SourceRecord` 消息中提取结构化候选（`decision / task / schedule / project / fact / conversation`），逐条绑定消息级证据与 `complete / partial` 完整性标记；
  - 通过内容指纹保证同一归档重复提取幂等不重复生成，并通过指纹 + 词元相似度（≥40%）暴露 `possible_duplicates`。
- 待审核队列治理与 Agent 隔离（`db.rs` / `commands.rs` / `lib.rs`）：
  - 新增 `extract_memory_candidates`、`review_memory_candidate`（支持 `confirm`、`edit_and_confirm`、`reject`、`merge_into`）、`memory_counts`、`list_effective_memories`；
  - `list_effective_memories` 与 `active` 查询严格过滤 `status='active' AND review_status IN ('user_authored','confirmed')`，禁止未经确认的候选向 Agent 生效；`update_memory` 亦禁止绕过审核直接将 `pending_review` 改为 `active`。
- 桌面端 UI 升级：
  - `ChatArchivePanel.tsx`：新增「提炼记忆候选」按钮、结果横幅（含来源完整性与规则版本）及一键跳转「前往待审核队列」；
  - `MemoryLibraryPanel.tsx`：新增「待审核队列」角标入口与状态筛选，分离展示 `reviewStatus` 与 `confidence`、提取元数据、疑似重复对比与「确认入库 / 编辑后确认 / 拒绝 / 合并到此记忆」操作流。

### 8.2 当前验证状态

- 前端测试（Vitest）：17 个测试文件、**77 项全部通过**（含新增的对话提炼候选与待审核队列测试）。
- 前端生产构建：`npm run build`（`tsc -b && vite build`）通过，1938 个模块。
- Rust 格式检查：`cargo fmt -- --check` 通过。
- Rust `dev-sqlite` 单元测试：**65 项全部通过**（含 `0009 → 0010` 迁移保留测试、M2 提取/幂等/重复检测/审核/合并及 Agent 隔离测试）。
- Rust 生产 `sqlcipher` 单元测试（使用 `.runtime/build-settings.json` 预编译 OpenSSL 3.6.3）：**65 项全部通过**（6.39s）。
- Rust 生产 `sqlcipher` 双二进制检查（`cargo check --bins`：`aura-desktop-console` + `aura-native-host`）：**通过**（0 错误）。

### 8.3 当前实现边界

- 当前 M2 自动提炼采用零外发、可复现的确定性规则引擎（`m2-rules-v1`）；若需接入云端 LLM 深度提炼，仍需结合隐私外发设置单独扩展模型路由分支。
- 真实登录网页采集端到端验收与 Windows 正式安装包打包（`build-windows.ps1`）仍待实机/用户操作验收，不以自动化测试替代。

---

## 9. 2026-12-13 W2 / AURA Memory M3（Project Graph 项目图谱与记忆冲突治理）

### 9.1 已写入代码

- 数据库迁移：`apps/desktop-console/src-tauri/src/migrations/0011_project_graph_and_conflicts.sql`（`CURRENT_SCHEMA_VERSION = 11`）：
  - 扩展 `projects`（新增 `description`、`goal`）与 `memories`（新增 `project_id` 外键索引）；
  - 新增 `entities`（`person / organization / device / product / location`）、`project_links`（支持 `source_kind = 'user_override'` 与 `locked = 1`，保证用户修正后的项目关联不被后续自动同步覆盖）与 `memory_conflicts`（记录冲突双方记忆 ID、原因、状态与裁决备注）。
- 记忆冲突检测引擎：`apps/desktop-console/src-tauri/src/project_graph.rs`：
  - 严格限制在同项目范围内扫描有效记忆，绝不跨项目合并证据；
  - 确定性识别“同主题相反决策/约束极性（如必须/采用 vs 禁止/不采用）”以及“同主题关键数值/IP/端口/日期/版本冲突”。
- 项目图谱聚合与冲突治理后端：`apps/desktop-console/src-tauri/src/db_projects.rs`、`commands.rs`、`lib.rs`：
  - 新增 10 个 Tauri 命令：`list_projects`、`create_project`、`update_project`、`delete_project`、`get_project_graph`、`link_project_item`、`unlink_project_item`、`upsert_project_entity`、`detect_project_conflicts`、`resolve_memory_conflict`；
  - `get_project_graph` 统一聚合项目下的 AI 对话（`SourceRecord`）、记忆（`Memory`）、日历事件（`TimelineEvent`）、人物/设备实体（`Entity`）、冲突列表与按时间倒序的综合时间线；
  - `resolve_memory_conflict` 支持 `resolved_keep_both / resolved_keep_a / resolved_keep_b / dismissed`，归档非保留方时写入新 revision 审计并完整保留双方来源快照。
- 桌面端 UI 接入：
  - `TimelineNav.tsx` & `App.tsx`：主导航新增「项目图谱」入口，挂载 `ProjectGraphPanel` 并支持直达原网页与跳转日历日期；
  - `ProjectGraphPanel.tsx` & `projectGraph.css`：提供项目列表与聚合计数、创建项目、综合时间线、记忆与左右双栏冲突裁决视图、关联对话与日程/实体管理。

### 9.2 当前验证状态

- 前端测试（Vitest）：18 个测试文件、**79 项全部通过**（含新增 `ProjectGraphPanel.test.tsx`）。
- 前端生产构建：`npm run build`（`tsc -b && vite build`）通过，1940 个模块。
- Rust 格式检查：`cargo fmt -- --check` 通过。
- Rust 生产 `sqlcipher` 单元测试：**70 项全部通过**（7.05s，含 `project_graph` 3 项冲突规则单测与 `project_graph_tests` 2 项多源聚合/用户覆盖持久化/冲突治理集成测试）。
- Rust 生产 `sqlcipher` 双二进制检查（`cargo check --bins`）：**通过**（0 错误）。

### 9.3 当前实现边界

- 当前实体关系与冲突检测以确定性规则与人工显式关联为主，尚未接入向量语义召回（M4）与跨端 PC/RDK 增量同步（M5）。
- 桌面端正式发布包尚未重新打包覆盖本机运行版本，需在阶段收口后执行 `build-windows.ps1` 并做真实桌面人工验收。

---

## 10. 2026-12-14 W1（AI 官方完整导出导入 + Obsidian Vault 增量连接器）

### 10.1 已写入代码

- 数据库迁移：`apps/desktop-console/src-tauri/src/migrations/0012_connectors_and_obsidian.sql`（`CURRENT_SCHEMA_VERSION = 12`）：
  - 新增 `connectors`（统一记录连接器类型、真实状态、配置、同步游标、最近同步时间与错误信息）、`obsidian_notes`（增量元数据 `file_mtime_ms`/`file_size`/`content_hash`、YAML Frontmatter、标签、双链与删除标记）与 `obsidian_notes_fts`（FTS5 全文索引）。
- AI 官方完整导出解析器：`apps/desktop-console/src-tauri/src/export_importer.rs`（`AURA-CON-003`）：
  - 支持 ChatGPT（`mapping` + `current_node` 主干遍历）、DeepSeek（`mapping/fragments` 与扁平 `messages`）及 Claude（`chat_messages`）官方 `conversations.json`；
  - 经由统一 `capture_source_record` 分批（≤50 条/批）以 `completeSourceVerified = true` 入库，自动将同 ID 的既有 `partial` DOM 快照升级为 `complete`，重复导入严格幂等。
- Obsidian Vault 增量连接器：`apps/desktop-console/src-tauri/src/obsidian_connector.rs`（`AURA-CON-007`）：
  - 必须由用户显式指定目录路径，拒绝空路径且绝不猜测默认 Vault；
  - 按 `file_mtime_ms + file_size` 跳过未修改笔记实现增量同步，解析 YAML Frontmatter、中英文内联 `#标签`（含中文标点紧邻标签）与 `[[双链]]` 并实时计算反向链接；
  - `append_obsidian_note` 在写入前强制比对磁盘实时 `SHA-256` 与 `expected_content_hash`，外部并发修改时直接拦截报错绝不覆盖用户正文；`delete_connector` 仅清索引不删原文件；提供 `open_obsidian_note_in_os` 打开已登记 Vault 内的原笔记。
- 桌面端 UI 接入：
  - `TimelineNav.tsx` & `App.tsx`：主导航新增「数据源」入口；
  - `ConnectorsPanel.tsx` & `connectorsPanel.css`：提供 Obsidian Vault 配置/增量同步/重建/暂停/断开、全文与标签/双链/反向链接浏览、防覆盖安全追加，以及 ChatGPT/DeepSeek/Claude 官方完整导出导入与报告视图。

### 10.2 当前验证状态

- 前端测试（Vitest）：19 个测试文件、**81 项全部通过**（含新增 `ConnectorsPanel.test.tsx`）。
- 前端生产构建：`npm run build`（`tsc -b && vite build`）通过，1942 个模块（1.60s）。
- Rust 格式检查：`cargo fmt -- --check` 通过。
- Rust 生产 `sqlcipher` 单元测试：**73 项全部通过**（7.19s，含新增 `connector_tests.rs` 3 项完整导出升级/幂等及 Obsidian 增量/反链/防覆盖冲突测试）。
- Rust 生产 `sqlcipher` 双二进制检查（`cargo check --bins`）：**通过**（0 错误）。

### 10.3 当前实现边界

- 当前 Obsidian 增量同步由用户手动触发或调用命令执行；后台实时文件系统 `watcher` 自动触发增量同步可作为后续优化补充。
- 真实用户本机导出的大型 `conversations.json` 与 `D:\全新知识库` 实机交互验收仍需在构建安装桌面正式版后由现场验证确认。





