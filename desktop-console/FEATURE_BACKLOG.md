# Personal Timeline 开发任务拆分（Feature Backlog）

> 文档版本：v0.1  
> 创建日期：2026-11-18  
> 上游依据：项目根目录 PRD.md（v0.1，12 个模块、122 项需求）  
> 适用项目：Personal Timeline（Tauri 2 + React 19 + TypeScript + Rust）  
> 文档性质：实施拆分建议；不是已批准排期，也不代表功能已经实现。

## 1. 使用规则

1. 保留 PRD 中的需求 ID；代码任务、测试、缺陷和后续 PR 均引用原 ID。
2. 本文件把每项需求拆成前端、Tauri/Rust 服务、数据库和测试工作。某一层不需要改动时，应在实施任务中明确写“无需改动”，不能为了凑层次制造代码。
3. 状态只允许使用：proposed、approved、in_progress、implemented、verified、deferred、rejected。新任务默认 proposed。
4. implemented 只表示代码完成；只有相关测试和验收通过后才能标记 verified。
5. “已有代码基础”不等于需求已完成。必须验证完整数据链路、错误路径、隐私边界和 UI 行为。
6. 本轮只建立开发任务拆分，不直接实现 122 项功能。

## 2. 当前代码基线（静态检查，2026-11-18）

| 层 | 已观察到的结构 | 对任务拆分的影响 |
|---|---|---|
| React UI | src/App.tsx 集中包含日历、日详情、事件详情、搜索、快速补记、设置和引导流程 | 新模块先沿用现有交互入口；功能增多后按 Calendar、Timeline、Review、Search、Projects、Settings 拆组件 |
| 前端 API | src/lib/api.ts 统一封装 Tauri invoke，并提供浏览器演示 fallback | 新命令必须同时补 API 包装和 demo fallback，避免浏览器测试与桌面行为分叉 |
| 前端类型 | src/types.ts | 与 Rust domain.rs 的序列化结构同步更新 |
| Tauri 命令 | src-tauri/src/commands.rs，由 src-tauri/src/lib.rs 注册 | 每个新增命令都要注册到 invoke handler，并补参数校验和错误映射 |
| Rust 领域层 | src-tauri/src/domain.rs | 放置跨命令复用的请求、响应、状态枚举和领域数据结构 |
| 数据库 | src-tauri/src/schema.sql、src-tauri/src/db.rs | 当前有 events、evidence、captures、activity_sessions、projects、analysis_jobs 等表；扩展字段前先建立版本化迁移 |
| 活动采集 | src-tauri/src/activity.rs | 已监听前台窗口切换并写入 activity_sessions；目前没有 AFK 空闲识别，也没有将活动会话读入日视图的命令 |
| 截图采集 | src-tauri/src/capture.rs | 已有当前活动窗口采集、进程/标题排除、哈希和过期清理；网站规则、应用独立策略、上传前本地敏感检测仍需补全 |
| AI 分析 | src-tauri/src/analysis.rs、provider.rs | 已有批量分析、模型适配、任务重试；敏感标记目前来自模型分析结果，不能替代上传前的本地隐私门禁 |
| 应用状态 | src-tauri/src/state.rs | 已有暂停、联网、分析运行和数据互斥状态；紧急暂停及细粒度来源授权仍需设计 |
| 测试 | src/App.test.tsx、src/lib/calendar.test.ts，以及 Rust 模块内单元测试 | 前端目前覆盖主界面、搜索、补记和截图预览；需补 API、数据库迁移、命令、隐私、时间边界和端到端场景 |

### 2.1 重要实现事实与风险

- activity_sessions 已记录前台窗口活动，但 get_day 当前只返回事件；活动数据尚未进入前端时间线。
- events 当前有 confidence，但没有独立的人工 review_status。不能继续把 low confidence 等同于待审核。
- analysis_jobs 已有批次、重试次数、下次重试时间和错误码；当前命令层没有完整的任务列表、详情、取消和手动重试管理入口。
- projects 表已存在，但当前 Tauri 命令列表尚无项目 CRUD、归档或项目时间线查询。
- PrivacyRule 类型包含 site，但当前采集排除逻辑只按进程名或窗口标题匹配；不能据此声称已经实现可靠的网站域名过滤。
- 模型返回的 sensitive 字段是在图像请求之后获得的结果，不是本地上传前敏感检测。SEC-02、SEC-03 和 CAP-05 必须建立真正的前置门禁。
- Database::open 当前通过执行 schema.sql 初始化结构；尚未发现版本化迁移 runner。DAT-07 应先于其他数据库结构扩展。
- 设置页的结构化导出按钮目前禁用；JSON、CSV 导出不能标记为已有能力。
- 项目工作区当前不是 Git 仓库，无法从 Git branch、HEAD 或 diff 判断现有修改历史。后续执行前仍应保留文件级快照，不得覆盖用户文件。

## 3. 跨模块先行任务（不计入 PRD 的 122 项）

| 任务 ID | 优先级 | 工作内容 | 交付与验收 |
|---|---|---|---|
| BASE-001 | P0 | 建立数据库 schema version 与迁移 runner；为每个迁移提供事务、失败回滚和旧数据兼容 | 从当前数据库升级到新 schema；重复启动不重复迁移；迁移中断可恢复；旧数据完整 |
| BASE-002 | P0 | 统一时间模型：事件/活动用可比较的时间戳保存，展示层按用户本地时区转换 | 覆盖跨日、夏令时、闰日、时区切换；禁止只用 HH:mm 推算跨日顺序 |
| BASE-003 | P0 | 统一前端与 Rust 的 API 契约和错误类型；新增命令同步更新 types、api、commands、lib 注册 | 每条命令有参数验证、成功/失败测试和浏览器 fallback |
| BASE-004 | P1 | 将 App.tsx 中的业务面板逐步拆成独立组件与 hooks，不改变现有交互行为 | 现有 App.test.tsx 通过；组件职责清晰；无无关视觉重构 |
| BASE-005 | P1 | 建立测试数据工厂、临时加密数据库和可控时钟/采集适配器 | 测试不依赖真实桌面前台窗口、真实模型 Key 或真实网络 |
| BASE-006 | P1 | 建立统一操作审计/诊断事件结构，为审核、隐私拦截、删除、备份和恢复提供追踪 | 审计不记录 API Key、密码或截图明文；用户可查询必要操作结果 |

## 4. 需求级开发拆分（122 项）

每行给出可执行的前端、服务/数据库和测试切片。实际编码时可以把同一数据模型或服务的多项需求合并成一个 PR，但 PR 必须保留全部关联需求 ID。

### 4.1 时间记忆中心（CAL）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| CAL-01 日历热力图 | P1 | 扩展 CalendarDay 与 Density，显示可解释的活动/事件密度图例 | get_month 返回明确的 daily_metrics；聚合 events 与 activity_sessions，定义去重口径 | 空白日、单事件日、高活动日及不同数据量的密度计算正确 |
| CAL-02 周视图 | P1 | 增加周/月视图切换和周时间轴 | 新增 get_week；按本地周起止时间查询活动和事件 | 周首尾、跨月、跨年和空周正确 |
| CAL-03 日视图 | P1 | DayPanel 增加活动、空闲、事件和未知区间分轨时间轴 | get_day 返回活动区间、事件和未知区间；db.rs 按时间排序 | 无截图活动可见；区间不重叠；缺失数据显示未知而非伪造 |
| CAL-04 每日统计 | P1 | 日详情增加有效活动时长、应用数、事件数和待审核数 | DB 聚合去重后的活动区间；区分空闲、锁屏和未知 | 重叠活动不重复计时；AFK 不计入有效时长 |
| CAL-05 每日 AI 回顾 | P1 | 增加每日回顾卡片和来源跳转 | 使用已确认事件和可靠活动摘要生成；day_summaries 增加生成来源/版本或独立 summary 表 | 无确认事件时不编造；每条总结可跳回依据 |
| CAL-06 每周 AI 回顾 | P2 | 增加周回顾入口和周摘要展示 | 按周汇总项目、事件和活动；缓存生成结果并支持重新生成 | 跨周事件只计入正确周；无证据内容不得出现 |
| CAL-07 历史上的今天 | P2 | 日详情增加往年同日记忆入口 | 新增同月同日查询，处理闰日策略 | 无历史记录、多个年份和 2 月 29 日场景正确 |
| CAL-08 记忆筛选 | P1 | 日历/日详情增加项目、应用、类型和审核状态筛选 | get_month/get_day 接收结构化过滤条件；补索引 | 组合过滤结果与单项过滤交集一致 |
| CAL-09 重要日期 | P2 | 日历提供重要日期标记、编辑和取消入口 | 新增 important_dates 表及 CRUD 命令 | 标记可持久化；删除日期标记不误删事件 |
| CAL-10 跨日事件 | P0 | 时间轴正确拆分或跨日延伸展示，并保留事件整体详情 | 统一 UTC/RFC3339 时间存储；迁移旧 event_date/start_time/end_time；查询按区间相交 | 午夜跨日、DST、闰日、时区变更、跨日拆分和时长计算正确 |

### 4.2 活动自动记录（ACT）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| ACT-01 活动时间线 | P0 | DayPanel 展示独立的 Activity 轨道，与 AI Event 明确区分 | 新增活动区间查询命令；复用 activity_sessions 写入链路 | 有活动无截图仍显示；删除事件不删除原始活动 |
| ACT-02 应用分类 | P1 | 展示应用分类并允许修改 | 新增 app_categories/app_rules；提供分类 CRUD 和分类匹配服务 | 未知应用默认未分类；用户规则优先于自动建议 |
| ACT-03 窗口切换识别 | P1 | 可按时间查看窗口切换记录 | 完善 activity.rs 前台事件边界和元数据；不采集键盘具体内容 | 快速切换、同应用不同窗口、窗口关闭均正确 |
| ACT-04 AFK 空闲识别 | P0 | 设置页提供空闲阈值；显示 AFK 状态 | Windows 输入空闲检测适配器（如 GetLastInputInfo）；增加设置字段和状态转换 | 注入时钟/输入状态测试阈值前后切换；锁屏单独处理 |
| ACT-05 空闲时间标记 | P0 | 时间轴显式显示 idle/locked/unknown 区间 | 活动数据增加 segment_type/status；空闲时关闭有效活动区间 | AFK 不计有效时间；未知区间不自动算工作 |
| ACT-06 活动自动合并 | P1 | 合并展示连续同应用活动，支持展开原始区间 | 增加查询层聚合，不破坏原始 session；定义最大间隔 | 聚合前后总时长一致；跨空闲区间不错误合并 |
| ACT-07 活动手动修正 | P1 | 提供时间、应用和分类编辑表单 | 新增 update_activity 命令及 activity_audit；校验时间顺序和冲突 | 修改可追溯；无效区间拒绝；原始记录可审计 |
| ACT-08 应用使用统计 | P1 | 增加日/周应用用时排行和分布图 | 按不重叠活动区间分组聚合；建立应用查询索引 | 多窗口重叠、跨日和 AFK 场景不重复累计 |
| ACT-09 项目活动识别 | P1 | 显示项目建议并允许接受/修改/拒绝 | 规则/模型产生 project suggestion；不未经用户确认直接覆盖项目归属 | 建议可追溯；用户拒绝后不立即重复提示 |
| ACT-10 活动异常检测 | P1 | 显示缺口、重叠、异常长会话和时间倒序提示 | 新增 activity integrity 检查服务 | 对已知异常样本准确告警；正常跨日会话不误报 |

### 4.3 智能截图采集（CAP）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| CAP-01 自定义采集周期 | P1 | 设置页支持间隔、上下限和生效范围 | 校验设置边界；capture loop 读取有效策略 | 小于最小值或大于最大值被拒绝；暂停立即生效 |
| CAP-02 应用独立策略 | P1 | 提供按应用采集/跳过/降频/仅元数据的规则编辑 | 新增 app_capture_rules；capture.rs 在截图前执行策略 | 每种策略分别验证不截图、降频和只写元数据 |
| CAP-03 网站排除 | P1 | 提供网站域名规则管理和测试反馈 | 先确定可靠域名来源（浏览器扩展或明确授权接口）；不能只猜窗口标题 | 子域名、IDN、浏览器多配置文件及无法识别时按保守策略处理 |
| CAP-04 区域脱敏 | P2 | 设置屏幕区域矩形并提供预览/删除 | 保存按显示器/DPI 归一化的区域；加密前遮挡像素 | DPI 缩放、旋转和多屏坐标下遮挡准确；原图不泄露被遮挡区域 |
| CAP-05 本地敏感识别 | P0 | 展示拦截原因与用户可控策略 | 评估离线 OCR/分类器；在截图外发队列前执行；不确定或检测失败时 fail closed | 使用合成密码/支付/身份样本验证拦截；证明敏感图像未进入 provider 请求 |
| CAP-06 截图质量控制 | P1 | 展示跳过原因和低质量截图状态 | capture.rs 增加黑屏、空白、重复、受保护内容质量检查；保存 reason code | 黑屏/空白/重复样本被正确处理，不产生虚假事件 |
| CAP-07 采集历史 | P1 | 新增采集历史面板，展示时间、来源、状态和过期情况 | 增加 capture history 查询命令和分页；必要时记录 skip reason | 分页稳定；已删除原图显示过期占位而非可访问状态 |
| CAP-08 采集异常提醒 | P1 | 显示权限、锁屏、受保护内容和图形接口错误解释 | 统一 capture error/status code 和诊断事件 | 每种错误显示正确提示；错误日志不含截图内容或密钥 |
| CAP-09 多显示器采集 | P2 | 提供逐屏授权和显示器选择 | 扩展 monitor workers 与 per-monitor capture policy | 默认不开启额外屏幕；拔插、旋转和 DPI 变化可恢复 |
| CAP-10 智能采集频率 | P2 | 展示当前动态间隔及用户设定的上限 | 根据窗口变化/活动状态调整 interval；硬性 clamp 到用户范围 | 频率不会超过用户设定上限；暂停/锁屏停止采集 |

### 4.4 AI 事件理解与分析（AI）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| AI-01 AI 事件审核中心 | P0 | 新增待审核列表，支持确认、修改、拒绝和证据查看 | events 增加独立 review_status；新增 review commands 和审核历史 | confidence 与 review_status 独立；拒绝事件不会混入已确认列表 |
| AI-02 事件自动分类 | P1 | 展示分类筛选和人工改分类入口 | 扩展 provider schema/domain 分类字段；保存分类和人工覆盖 | 未知分类可回退；人工修改不被模型覆盖 |
| AI-03 项目自动识别 | P1 | 事件详情显示项目建议和确认动作 | 将 project matching 结果存为 suggestion，不直接写入正式 project | 建议包含依据；用户可拒绝或重新指定 |
| AI-04 事件重复检测 | P0 | 重复事件提示、合并建议和冲突处理 | 为 capture batch/observation/event 建立稳定幂等键；增加重复检测 | 同批重试不重复创建；相似但不同时间的事件不误合并 |
| AI-05 跨截图事件合并 | P1 | 事件详情展示多截图证据和合并时间范围 | 建立连续活动聚合策略；保留每张 capture 到 event 的关联 | 同一活动跨截图可合并；原始证据仍可逐张追溯 |
| AI-06 AI 事件纠错 | P0 | 编辑标题、摘要、时间、分类和项目，并提示人工修改状态 | 增加人工覆盖字段/版本或审计；重新分析采用 merge policy | 用户修改在重新分析后不被静默覆盖 |
| AI-07 事件重新分析 | P1 | 提供按事件/日期/证据重新分析入口和进度 | 增加 reanalysis job、原因、provider/schema 版本和结果版本 | 重试幂等；旧结果可追溯；失败不丢原事件 |
| AI-08 重要程度判断 | P1 | 展示重要程度和用户调整入口 | 规范 importance 字段来源和人工 override | 模型评分与人工调整分开保存 |
| AI-09 每日智能总结 | P1 | 展示带来源链接的每日总结 | 复用 CAL-05 总结服务；只选用符合审核策略的记忆 | 未确认事件按策略排除或标注不确定；每段可回溯 |
| AI-10 AI 分析成本统计 | P1 | 设置/任务面板展示模型、调用次数、Token 和估算成本 | 扩展 usage 结构；聚合 analysis_jobs usage_json；维护价格配置版本 | 无 usage 的供应商显示未知而非虚构金额 |
| AI-11 模型能力检测 | P1 | 模型设置页提供连接/图片/结构化输出检测结果 | provider 增加 capability probe 和结构化错误 | 无效 Key、无图像能力、无结构化输出分别可诊断 |
| AI-12 分析任务管理 | P0 | 新增任务队列、失败原因、最近成功时间和手动重试 | 增加 list/get/retry/cancel job commands；复用 analysis_jobs 重试状态 | 任务状态完整；取消/重试幂等；原始证据不因失败丢失 |

### 4.5 记忆证据中心（EVD）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| EVD-01 多证据关联 | P1 | 事件详情按来源展示多条证据 | 校验 evidence 与 event/capture 关联完整；必要时增加关联表 | 一个事件可关联多来源；删除一条证据不误删其他证据 |
| EVD-02 证据时间轴 | P1 | 增加按时间排序的证据轨道 | 新增 event evidence timeline 查询和分页 | 证据时间与事件时间正确排序 |
| EVD-03 原始截图定位 | P1 | 展示采集时间、来源窗口、原图可用性和过期时间 | 统一 evidence locator/status；原图读取仍经解密接口 | 过期/缺失/解密失败状态明确；不泄露本机路径 |
| EVD-04 证据来源分类 | P1 | 为截图、窗口、手动、文件、网页、聊天、Git 使用明确图标和标签 | Rust/TS 使用一致 EvidenceType 枚举；未知类型可兼容 | 类型映射一致；未知来源不导致崩溃 |
| EVD-05 证据可信度 | P2 | 展示证据与事件的关联解释 | 定义关联说明字段；避免把模型分数称为客观可信度 | 解释可回到来源；缺证据时显示未知 |
| EVD-06 证据删除管理 | P0 | 删除前预览影响范围，显示删除结果 | 统一删除事务和文件清理顺序；覆盖 event/evidence/capture/job/index | 文件删除失败可恢复/重试；不留孤儿引用；删除影响范围准确 |
| EVD-07 证据过期管理 | P1 | 过期证据显示明确占位、过期时间和原因 | expire_screenshots 同步更新 evidence availability 和 locator | 原图删除后事件仍在；UI 不允许打开过期原图 |
| EVD-08 证据重新关联 | P2 | 允许用户将证据改关联到正确事件 | 增加安全的 reassign command 和关联审计 | 重新关联不复制或丢失证据；原关联可追溯 |
| EVD-09 事件来源说明 | P0 | 事件详情解释由哪些活动、截图或手动输入形成 | 查询 evidence + activity references；返回来源时间、类型和摘要 | 每条 AI 事件都能说明依据；无依据时明确显示 |
| EVD-10 证据操作历史 | P2 | 展示删除、恢复、过期、关联变更历史 | 新增 evidence_audit 表和只读查询 | 操作人/时间/动作/对象完整；不记录敏感正文 |

### 4.6 记忆搜索（SRC）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| SRC-01 日期范围筛选 | P1 | 搜索面板增加日期范围控件 | search_events 接收 from/to；DB 按日期范围过滤 | 起止日期包含边界；跨年范围正确 |
| SRC-02 项目筛选 | P1 | 增加项目选择器 | 复用 project filter 和项目索引 | 项目别名和空项目筛选行为明确 |
| SRC-03 应用筛选 | P1 | 增加应用/网站筛选项 | 通过 activity/evidence 来源关联过滤；网站数据须来自可靠授权来源 | 无应用元数据时不误匹配 |
| SRC-04 类型筛选 | P1 | 支持 AI 事件、活动、截图、手动记忆类型筛选 | 搜索查询加入 record_type | 各类型结果可独立查询和组合 |
| SRC-05 置信度/审核筛选 | P1 | 分别提供 confidence 和 review_status 筛选 | DB 分别过滤两类字段 | high + pending 等组合不会混淆 |
| SRC-06 组合搜索 | P1 | 关键词、日期、项目、应用、类型条件可组合 | 统一 SearchFilter DTO；FTS5 与语义候选复用同一过滤器 | 多条件 AND/OR 语义固定且有测试 |
| SRC-07 搜索结果高亮 | P1 | 高亮命中字段并展示上下文 | 返回 match fields/snippet offsets；避免只返回摘要 | 中文、英文和特殊字符高亮正确 |
| SRC-08 相似记忆推荐 | P2 | 事件详情展示相似记忆 | 先实现本地相似候选；若用云模型须明确披露发送内容 | 推荐附相似依据；不把无关结果伪装为相关 |
| SRC-09 搜索历史 | P2 | 搜索面板展示最近搜索和清除入口 | 本地存储 query/filter/time；提供清除命令或本地设置 | 关闭/清除后不再显示；默认不上传 |
| SRC-10 自然语言记忆查询 | P2 | 提供问答界面，答案逐条附来源 | 本地检索候选后再生成回答；限制候选数量和外发字段 | 无检索证据时回答不知道；引用可打开原记忆 |

### 4.7 项目记忆（PRJ）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| PRJ-01 项目自动创建建议 | P2 | 展示疑似新项目建议，用户确认后创建 | 根据活动/事件聚类生成 suggestion；不自动写正式项目 | 重复建议去重；拒绝后遵循冷却策略 |
| PRJ-02 项目手动管理 | P1 | 项目列表、创建、编辑、合并、归档、删除 | 复用 projects 表，新增 CRUD/merge/archive commands | 删除前处理关联事件；合并后引用一致 |
| PRJ-03 项目历史时间线 | P1 | 项目页展示活动、事件、里程碑和证据 | 新增 get_project_timeline，按时间分页 | 多来源按时间排序；项目过滤准确 |
| PRJ-04 项目进展总结 | P2 | 项目页展示日/周/月摘要 | 基于项目确认记忆生成并缓存版本 | 摘要有来源；无活动时不生成虚构进展 |
| PRJ-05 项目里程碑 | P2 | 添加、编辑和查看里程碑 | 新增 project_milestones 表或统一 anchor 关系 | 里程碑时间可修正；关联事件可追溯 |
| PRJ-06 项目相关记忆 | P2 | 展示相关事件、决定和讨论入口 | 组合项目过滤与相似记忆检索 | 结果附来源；用户可移除错误关联 |
| PRJ-07 项目活动统计 | P1 | 展示投入时间、活跃日期和变化 | 聚合 activity_sessions 并排除 idle/overlap | 统计口径清楚；跨日区间不重复 |
| PRJ-08 项目上下文恢复 | P1 | 提供上次活动、最近进展、未解决事项和证据摘要 | 新增 project_context query；使用可追溯字段 | 无数据时显示空状态；不得推断未证实的待办 |
| PRJ-09 项目关联证据 | P1 | 项目页展示截图、活动和手动来源 | 通过 project -> event/activity -> evidence 查询 | 证据删除后项目页同步反映 |
| PRJ-10 项目状态管理 | P1 | 支持进行中、暂停、完成、归档状态 | projects.status 枚举校验和状态变更命令 | 状态筛选准确；归档项目历史仍可查 |

### 4.8 手动记忆与补记（MAN）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| MAN-01 指定具体时间 | P1 | 补记表单允许选择实际发生日期和时间 | ManualNoteInput 增加 occurred_at；不再默认只用创建时刻 | 指定时间与创建时间分开保存 |
| MAN-02 自定义开始与结束时间 | P1 | 表单增加开始/结束时间 | 增加 start_at/end_at 并验证顺序 | 结束早于开始时拒绝；跨日区间可保存 |
| MAN-03 记忆分类 | P1 | 补记表单提供工作/生活/学习/会议等分类 | 增加 category 字段和可扩展枚举 | 分类筛选与展示一致 |
| MAN-04 关联项目 | P1 | 项目选择器支持选择或清除项目 | 使用 project_id 或规范化 project reference | 项目改名后历史关联不丢失 |
| MAN-05 添加标签 | P1 | 标签输入、建议和移除 | 新增 tags 与 event_tags 关联表 | 同名标签去重；删除标签不删除事件 |
| MAN-06 添加附件 | P2 | 支持用户主动选择图片/文件并显示附件状态 | 附件单独加密存储、类型/大小校验和保留策略 | 恶意/超大/损坏文件被拒绝；删除时清理文件 |
| MAN-07 离线活动补记 | P1 | 提供“未使用电脑的活动”补记入口 | 复用 manual note，记录 source=manual_offline | 离线可保存；恢复联网不重复上传或生成 |
| MAN-08 编辑历史 | P2 | 详情中查看修改记录 | 增加 manual_note_audit/event_audit | 每次修改可追溯；敏感正文按策略处理 |
| MAN-09 关联已有事件 | P1 | 保存前展示可能重复项，支持关联/合并/仍然新建 | 用时间窗口、文本和项目做候选去重；保留用户选择 | 不强制合并；相似项可查看来源 |
| MAN-10 快速语音补记 | P2 | 提供语音录入、识别文本确认界面 | 评估本地/云端语音方案；录音保留必须单独授权 | 用户确认转写后才保存；默认不保留原始录音 |

### 4.9 隐私与安全中心（SEC）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| SEC-01 隐私规则管理 | P1 | 增加应用、窗口标题、网站规则 CRUD、启停和规则测试 | 统一 rule evaluator；修复 site 规则必须匹配可靠域名来源 | 规则命中可解释；无域名来源时不假称过滤成功 |
| SEC-02 敏感内容识别 | P0 | 显示本地检测策略和拦截记录 | 复用 CAP-05 的本地检测服务；定义密码/支付/身份信息覆盖范围 | 敏感样本在请求构建前被拦截 |
| SEC-03 上传前审核 | P0 | 展示上传前检查状态、拦截原因和发送范围 | 在 analysis.rs provider.analyze 前建立 fail-closed gate；过滤/脱敏后才可入队/外发 | 模拟检测不可用时请求不发出；网络日志证明无原图外传 |
| SEC-04 本地模式 | P1 | 设置页提供仅本地模式状态和功能说明 | 禁止外部模型调用；区分本地记录、搜索和云模型能力 | 网络抓包/Mock provider 证明本地模式不请求外部服务 |
| SEC-05 分来源授权 | P1 | 对截图、窗口、网页、文件等来源提供独立授权 | source_permissions 持久化；各采集器统一检查授权 | 未授权来源不能采集或外发 |
| SEC-06 自动暂停策略 | P2 | 设置时间段/场景规则和下次生效提示 | 新增 pause_schedules；后台按本地时区执行 | 跨日时间段、夏令时和规则冲突处理正确 |
| SEC-07 隐私活动日志 | P1 | 展示采集、跳过、上传、拦截和删除记录 | 写入 privacy_audit；敏感字段脱敏和分页 | 操作记录完整但不保存密码、API Key 或截图明文 |
| SEC-08 数据保留策略 | P1 | 分别设置截图、事件、活动、任务日志保留期限 | 扩展 retention policy 和 cleanup jobs | 每种数据按自己的期限清理；关联占位保持一致 |
| SEC-09 一键紧急暂停 | P0 | 显示全局紧急暂停按钮和队列处置说明 | 原子设置 pause state；立即阻止 capture 和 provider 请求；定义队列暂停/取消策略 | 正在采集/准备上传/重试状态下点击后均不能继续外发 |
| SEC-10 完全清除验证 | P1 | 清除后展示数据库、截图、队列和密钥清理结果 | 统一 wipe service，覆盖 SQLCipher、文件、队列、索引和 Credential Manager | 部分删除失败可报告并重试；不谎报完全清除 |

### 4.10 数据管理与备份（DAT）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| DAT-01 JSON 导出 | P1 | 提供范围选择、预览和导出结果 | 输出带 schema_version 的 JSON；明确事件、活动、项目和证据引用结构 | 导出可解析；不含 API Key/主密钥；导入前可校验 |
| DAT-02 CSV 导出 | P1 | 提供字段选择和 CSV 导出 | 为活动/事件生成稳定列和 UTF-8 BOM/转义策略 | Excel 中文、逗号、换行和引号字段正确 |
| DAT-03 加密备份 | P1 | 提供备份创建、密码/密钥提示和文件位置 | 定义 KDF、加密容器、完整性校验和恢复密钥流程 | 错密码/篡改文件失败关闭；备份不泄露明文 |
| DAT-04 数据恢复 | P1 | 恢复前显示版本、数据量和覆盖/合并预览 | 先验证备份，再事务恢复；失败回滚 | 损坏备份不污染当前库；覆盖/合并结果确定 |
| DAT-05 存储空间统计 | P1 | 显示数据库、截图、索引、备份大小 | 查询文件系统和数据库大小；避免扫描阻塞 UI | 大目录异步统计；数值与实际文件大小接近 |
| DAT-06 自动清理 | P1 | 设置各类数据保留期限和清理预览 | 后台清理任务、幂等删除和审计 | 只删除过期项；文件/DB 状态一致 |
| DAT-07 数据库迁移 | P0 | 升级失败时显示可理解错误和恢复建议 | 实现 schema version、按版本迁移、事务与备份策略 | 空库、当前版本旧库、重复迁移、中断恢复均通过 |
| DAT-08 选择性删除 | P1 | 按日期、项目、来源、类型选择删除范围 | 新增 delete_by_filter；先计算影响范围再事务删除 | 删除边界精确；不删除范围外数据 |
| DAT-09 备份计划 | P2 | 提供手动/周期备份设置、最近备份状态 | 后台 scheduler、失败重试和空间限制 | 睡眠/离线/磁盘满时恢复策略明确 |
| DAT-10 数据完整性检查 | P1 | 展示事件、证据、索引和文件引用检查结果 | 新增 integrity checker，检查孤儿行、缺失文件和 FTS 一致性 | 对故意构造的损坏可检测；修复前先备份 |

### 4.11 桌面壁纸与系统体验（DES）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| DES-01 多显示器独立布局 | P2 | 为每台显示器提供独立布局配置 | wallpaper.rs 按 monitor identity 保存布局 | 插拔/重排后布局映射稳定 |
| DES-02 显示器选择 | P2 | 设置页列出显示器并支持启停 | 获取 monitor inventory 和 per-monitor enabled state | 断开显示器后配置保留且不崩溃 |
| DES-03 日历透明度 | P2 | 提供透明度滑块和即时预览 | 保存 opacity 设置并传入壁纸渲染 | 重启后设置保持；文字对比度可读 |
| DES-04 壁纸主题 | P2 | 深色、浅色和基础自定义主题切换 | 主题设置持久化；CSS token 统一 | 所有面板和状态颜色同步切换 |
| DES-05 桌面小组件 | P2 | 展示今日关键记忆和少量摘要 | 提供轻量 widget payload 和刷新事件 | 不加载完整历史；无数据时空状态明确 |
| DES-06 最近活动 | P1 | 桌面或主界面提供最近活动列表 | 新增 recent activity query | 排序正确；隐私排除和删除规则一致 |
| DES-07 智能隐藏 | P2 | 提供全屏/场景隐藏设置 | 检测全屏窗口并控制壁纸层显示 | 全屏进入/退出不闪烁；用户可关闭该策略 |
| DES-08 快捷操作 | P1 | 提供快速暂停、补记和搜索入口 | 扩展 hotkey/tray commands，统一动作处理 | 快捷键冲突可见；动作不会重复触发 |
| DES-09 系统托盘管理 | P1 | 展示后台运行状态和托盘入口 | 完善 tray 状态、打开主界面、暂停和退出 | 退出确实停止 worker；暂停状态与 UI 同步 |
| DES-10 显示器恢复 | P2 | 布局恢复失败时给出状态提示 | 完善 wallpaper monitor/DPI/Explorer recovery | 显示器插拔、Explorer 重启、100%–200% DPI 验收 |

### 4.12 AI 智能洞察（INS）

| 需求 ID | 优先级 | 前端任务 | Rust / API / 数据库任务 | 验收测试 |
|---|---:|---|---|---|
| INS-01 每日总结 | P1 | 复用每日回顾卡片 | 复用 CAL-05/AI-09，不建立重复生成链路 | 与 CAL-05 口径一致且有来源 |
| INS-02 每周总结 | P1 | 复用周回顾入口 | 复用 CAL-06，增加项目进展和待确认统计 | 周范围和项目归属正确 |
| INS-03 每月总结 | P2 | 增加月度回顾页 | 月度聚合、缓存、版本和来源 | 跨月事件不重复；无依据内容不生成 |
| INS-04 重要决策提取 | P2 | 决策候选列表，用户确认/修改/拒绝 | 从已确认记忆提取 decision candidates，保留 evidence refs | 决策必须附原始证据；模型建议不自动成为事实 |
| INS-05 项目进展分析 | P2 | 项目页展示进展变化和里程碑 | 复用项目时间线和总结服务 | 进展结论可回溯到时间段和事件 |
| INS-06 时间分布分析 | P1 | 按项目、应用、类别展示时间分布 | 复用 ACT-08 聚合服务和相同统计口径 | 总时长与活动时间线汇总一致 |
| INS-07 活动规律分析 | P2 | 展示重复活动模式及用户关闭入口 | 只基于可观测活动模式；禁止心理/人格推断 | 每条模式有样本与时间范围；样本不足时不输出 |
| INS-08 历史关联发现 | P2 | 展示跨日期相关事件及关联理由 | 本地相关性检索，必要时受控语义排序 | 每条关联可查看共同项目/实体/证据 |
| INS-09 记忆回顾提醒 | P2 | 提醒中心、频率控制和关闭入口 | reminder policy 与本地调度；默认低频 | 关闭后不再提醒；不在暂停/免打扰时打扰 |
| INS-10 长期记忆摘要 | P2 | 展示项目/主题摘要、更新和纠错入口 | 维护摘要版本、来源、更新时间和失效机制 | 原始记忆变更后摘要可重算；旧版本可追溯 |

## 5. P0 第一阶段执行顺序

以下顺序优先建立“记录完整、记忆可信、隐私安全”的核心闭环。实际开始每个任务前，仍要重新检查当前代码和数据库状态。

| 顺序 | 任务 | 主要交付 | 前置依赖 |
|---:|---|---|---|
| 1 | BASE-001 数据库迁移框架 | 可安全增加字段、表和索引 | 无 |
| 2 | BASE-002 时间模型 | 统一时间存储、查询和本地展示 | 无；迁移框架需先可用 |
| 3 | ACT-01 活动时间线 | activity_sessions 接入日视图 | BASE-001、BASE-002 |
| 4 | ACT-04 / ACT-05 AFK 与空闲区间 | 有效活动时间统计可信 | BASE-001、BASE-002 |
| 5 | CAL-10 跨日事件 | 跨日查询、展示和统计正确 | BASE-002 |
| 6 | AI-01 审核状态 | confidence 与 review_status 分离 | BASE-001 |
| 7 | AI-04 去重与幂等 | 重试不重复创建事件 | BASE-001 |
| 8 | AI-06 人工修改保护 | 用户修正不被模型覆盖 | AI-01、BASE-001 |
| 9 | AI-12 任务管理 | 查看、重试和诊断任务 | 现有 analysis_jobs，BASE-003 |
| 10 | CAP-05 / SEC-02 本地敏感检测 | 上传前本地检测 | 隐私检测技术选型 |
| 11 | SEC-03 上传前门禁 | 检测通过才允许外发 | CAP-05 |
| 12 | SEC-09 紧急暂停 | 原子停止采集和外发 | 现有 pause 状态梳理 |
| 13 | EVD-06 删除闭环 | 数据库、截图文件、索引一致删除 | BASE-001、BASE-006 |
| 14 | EVD-09 来源说明 | 事件能解释其证据来源 | ACT-01、EVD-01 基础 |

## 6. 关键依赖关系

- BASE-001 是所有新增表、字段、索引和枚举持久化的共同前置任务。
- BASE-002 是 CAL-10、ACT-04/05、ACT-08、PRJ-07 和所有跨日统计的共同前置任务。
- ACT-04 先于 ACT-05；ACT-05 先于 CAL-04、ACT-08 和 PRJ-07 的可信统计。
- AI-01 先于 SRC-05；AI-06 依赖审核状态和人工修改审计。
- AI-04 先于 AI-05；去重键必须能关联原始 capture、analysis job 和 event。
- CAP-05 是 SEC-02/03 的共享隐私检测能力；不要实现两套互相矛盾的敏感检测。
- PRJ-02 先于 PRJ-03/04/06/07/08/09/10 和 SRC-02。
- EVD-01/03/04 先于 EVD-02/05/08/09/10。
- DAT-07 先于 DAT-03/04/06/08/09/10 中涉及 schema 或批量数据变更的部分。
- CAL-05 与 AI-09、CAL-06 与 INS-02、ACT-08 与 INS-06 应复用同一服务和统计口径，避免重复实现。

## 7. 每项开发任务的完成定义（Definition of Done）

每个 PRD 需求至少满足以下条件后才能标记 verified：

1. 前端：加载、空数据、错误、离线和操作中状态明确；键盘可操作；减少动态效果设置得到遵守。
2. API：前端类型、api wrapper、Tauri command、invoke handler 和 Rust domain 类型一致；输入经过校验。
3. 数据库：涉及 schema 的任务包含版本化迁移、索引、事务、旧数据兼容和失败回滚测试。
4. 隐私：涉及采集或外发的任务验证实际数据路径；不把 UI 设置存在等同于后端保护生效。
5. 证据：AI 生成内容可追溯；模型置信度与用户审核状态分离。
6. 测试：有单元测试；跨层行为有集成测试；关键用户流程有 React 测试。
7. 回归：运行相关前端测试、构建、Rust 测试和 Clippy；失败必须记录原因，不能标记 verified。
8. 文档：更新 PRD/本 backlog 的状态、实现文件、测试结果和遗留问题。

## 8. 推荐验证命令

在当前项目 README 已记录的开发配置下执行：

~~~powershell
npm test
npm run build
cargo test --manifest-path src-tauri/Cargo.toml --no-default-features --features dev-sqlite
cargo clippy --manifest-path src-tauri/Cargo.toml --no-default-features --features dev-sqlite --all-targets -- -D warnings
~~~

发布构建仍使用默认 SQLCipher feature；dev-sqlite 仅用于本地开发和测试，不得替代发布数据库。

## 9. 第一批建议拆成独立 PR 的任务包

| PR 包 | 范围 | 原因 |
|---|---|---|
| PR-01 数据库与时间基础 | BASE-001、BASE-002、BASE-003 | 先稳定迁移与时间契约，避免后续反复改 schema |
| PR-02 活动时间线 | ACT-01、CAL-03 | 把已有活动记录真正展示出来 |
| PR-03 AFK 与统计 | ACT-04、ACT-05、CAL-04 | 先让有效活动时长可信 |
| PR-04 AI 审核闭环 | AI-01、AI-06、SRC-05 | 独立人工审核状态和修改保护 |
| PR-05 任务幂等与管理 | AI-04、AI-12、AI-07 | 处理重复生成、失败恢复和重新分析 |
| PR-06 隐私外发门禁 | CAP-05、SEC-02、SEC-03、SEC-09 | 这是产品可信度和用户安全的关键边界 |
| PR-07 证据可追溯与删除 | EVD-06、EVD-09、BASE-006 | 让来源说明和删除闭环可验证 |
| PR-08 跨日时间线 | CAL-10 | 在时间模型稳定后补齐跨日显示和统计 |

## 10. 状态记录模板

每个任务开始实施时，在对应任务或 PR 中记录：

- 需求 ID：
- 当前状态：
- 代码入口：
- 新增/修改文件：
- 数据库迁移版本：
- 前端行为：
- Rust/API 行为：
- 隐私与数据生命周期影响：
- 测试命令与结果：
- 未解决问题：
- 验收人/验收日期：

---

**拆分结论：** 122 项 PRD 需求已映射到前端、Rust/API、数据库和测试工作；真正开工时应先完成数据库迁移与时间模型，再推进活动记录、AI 审核、隐私门禁和证据闭环。P1/P2 按依赖和实际使用反馈排期，不建议一次性并行开发全部模块。

## 11. 实施记录

### BASE-001 数据库版本管理与迁移框架

- 状态：implemented（开发数据库测试通过；生产 SQLCipher 构建待环境验证）
- 实现文件：`src-tauri/src/migrations.rs`、`src-tauri/src/migrations/0001_initial.sql`、`src-tauri/src/db.rs`、`src-tauri/src/lib.rs`
- 迁移版本：当前为 2；使用 SQLite `PRAGMA user_version` 保存版本
- 兼容策略：版本 0 的现有数据库通过幂等初始迁移登记为版本 1；`CREATE ... IF NOT EXISTS` 不重建现有表，现有事件、项目、证据和补记数据保留
- 安全策略：迁移在 `IMMEDIATE` 事务中执行；结构校验和版本号写入在同一事务内；未知的更高版本拒绝启动；连接仍先应用 SQLCipher Key 与 memory security 设置
- 测试：Rust 测试 19 passed、0 failed；覆盖新库初始化、重复迁移无操作、旧 schema 数据保留、迁移失败回滚、未来版本拒绝和 Database reopen 持久化；Clippy（dev-sqlite、all targets、-D warnings）通过
- 环境阻塞：默认 SQLCipher `cargo check --all-targets` 因当前 Runner 找不到 `perl`，vendored OpenSSL 构建失败；不是 Rust 源码诊断。发布 feature 尚未在本环境验证
- 后续迁移约定：新增 `0002_*.sql` 等文件，并在 `migrations.rs` 注册连续版本；已发布迁移文件不得修改

### BASE-002 统一时间模型

- 状态：implemented（Rust 开发数据库与前端测试/构建通过；默认 SQLCipher 发布构建仍受当前 Runner 缺少 Perl 阻塞）
- 迁移版本：`0002_event_utc_timestamps.sql`；新增 `events.start_at_utc`、`events.end_at_utc` 和 UTC 区间索引
- 兼容策略：历史记录的 UTC 字段保持 NULL，不猜测未保存的历史时区；原有 `event_date/start_time/end_time` 字段继续作为旧记录回退展示
- 写入规则：AI 返回的 RFC3339 起止时间按 UTC instant 保存；手动补记仅在选定日期等于当前本地日期时写入精确当前 instant；编辑事件按本机本地时区解析墙上时间，DST 重复时间选择较早 instant，不存在的本地时间拒绝保存
- 查询与展示：按本地午夜计算日区间，再转换 UTC 查询；支持跨午夜事件同时出现在相交的两个本地日期；前端按当天边界裁剪显示区间（00:00/24:00）；搜索、合并排序使用 UTC instant 优先
- 拆分：使用本地时间解析为 UTC instant，支持跨午夜拆分并保留两段的绝对时间边界
- 测试：Rust 19 passed、0 failed；前端 8 passed、0 failed；`npm run build`、Clippy（dev-sqlite、all targets、-D warnings）和 `cargo fmt --check` 通过；覆盖跨午夜双日查询和跨午夜拆分
- 限制：时区语义采用运行设备的系统本地时区；切换系统时区后，同一 UTC instant 会按新本地时区重新显示。尚未引入可由用户选择的 IANA 时区设置

### BASE-003 统一前端与 Rust API 契约和错误类型

- 状态：implemented（Rust 与前端验证通过）
- Rust 契约：所有 Tauri commands 使用 `CommandResult<T> = Result<T, ApiError>`；错误统一包含 `code`、`message`、`retryable`，采用 camelCase 序列化
- 错误映射：数据库、IO、JSON、加密、Provider、网络、授权、NotFound、Validation、Windows 平台错误映射到稳定 code；网络错误可重试，输入/授权错误不可重试；旧字符串错误保留兼容映射
- 前端契约：`ApiError` / `normalizeApiError` 统一处理结构化 Tauri 错误、旧字符串和普通 Error；桌面 invoke 与浏览器 fallback 使用一致的异常类型
- 参数验证：日历年月、日期、补记内容、事件编辑时间、合并 ID 和拆分时间在 API 边界校验；Rust 数据层继续执行权威校验
- 命令注册：本任务未新增命令，现有 `lib.rs` invoke_handler 注册表保持单一入口
- 测试：Rust 22 passed、0 failed；前端 16 passed、0 failed；`npm run build`、Clippy（dev-sqlite、all targets、-D warnings）及 `cargo fmt --check` 通过；新增 API 错误映射、JSON 序列化、浏览器 fallback 和参数验证测试

### BASE-004 App.tsx 组件与 Hook 拆分

- 状态：implemented（前端测试与生产构建通过）
- 已提取组件：`CalendarGrid`、`DayPanel`、`EventDetail`、`SearchOverlay`、`CaptureOverlay`、`SettingsOverlay`、`Onboarding`、共享 `ModalFrame`、`SettingToggle` 和 `Density`
- 已提取 Hook：`useKeyboardShortcuts`，统一管理 Ctrl/Cmd+K 搜索、Ctrl/Cmd+N 补记、Ctrl/Cmd+, 设置、Esc 关闭、方向键日期移动和 T 回到今天
- 状态所有权：App 继续拥有应用级 bootstrap、选中日期、事件详情、overlay 和数据刷新状态；子组件通过显式 Props/callback 通信；DayPanel 使用 `detailContent` slot，不改变详情状态所有权
- 行为边界：没有进行视觉重构；原有面板样式、快捷键、搜索触发方式、截图预览、设置保存和手动补记流程保持不变
- 测试：`npm test` 23 passed、0 failed（8 个测试文件）；`npm run build` 通过；新增 CalendarGrid、DayPanel、CaptureOverlay、SettingsOverlay 和 useKeyboardShortcuts 的组件/Hook 测试；原有 5 项 App 集成测试全部通过

### BASE-005 测试基础设施与可控外部依赖

- 状态：implemented（开发测试配置通过）；生产 SQLCipher 构建受当前主机缺失 Perl 阻塞，发布验收未通过
- 新增 `Clock` / `SystemClock`，数据库写入时间通过可注入时钟；`Database::open` 保持生产默认时钟，`open_with_clock` 仅供 crate 内测试夹具注入
- 新增 `#[cfg(test)] test_support`：`FixedClock`（set/advance）、`TestDatabase`（临时目录/文件数据库/固定时钟）、手动记录/候选事件/视觉观察/截图记录工厂
- 新增 `CaptureAdapter` 边界；生产 `WindowsCaptureAdapter` 仍委托原有 Windows 前台窗口与 DXGI 采集实现；测试 `FakeCaptureAdapter` 覆盖正常帧、前台失败、采集失败、隐私排除和尺寸归一化
- 数据库测试共用临时数据库夹具；两项跨午夜测试使用注入时钟，避免错误的 `self.clock` 测试引用
- `dev-sqlite` 测试：28 passed、0 failed；Clippy（dev-sqlite、all targets、-D warnings）通过；`cargo fmt --check`、前端 23 项测试和生产前端构建通过
- SQLCipher 默认 feature 测试无法启动：vendored OpenSSL 构建报告 `perl` 不存在；当前 PATH 亦未发现 Perl、CMake、MSVC `cl`/`nmake` 或 OpenSSL。不得以 `dev-sqlite` 替代生产加密；需准备 Windows C++ Build Tools 与 Perl 后重新验证 SQLCipher
- 启动项：设置保存时通过 Tauri autostart 插件 enable/disable；启动时读取持久化 `launchOnStartup` 并同步启用（失败记录 warning，不阻断主程序）
- 日用/发布状态：尚未生成并验收 NSIS/MSI 安装包；WorkerW 壁纸与 DXGI 截图仍需真实 Windows 桌面、多显示器/DPI 和长时间运行验收；在此之前不标记为 daily-use ready

### DESK-001 Windows 桌面快捷控件 MVP

- 状态：实现完成，代码/前端构建与开发数据库测试通过；Windows 桌面实机验收待完成
- 新增独立 `widget` WebView 窗口：330×184、无边框、可拖动、置顶、跳过任务栏；Windows 专属创建，其他平台不创建
- 控件复用现有 bootstrap 与 `set_recording_paused` 命令，可暂停/继续记录；可打开完整日历、快速补记和搜索
- 新增 `activate_widget` 命令：白名单校验动作、激活现有主壁纸交互层、向主窗口发出对应事件，并隐藏控件
- 关闭按钮采取隐藏而非退出；系统托盘增加「显示桌面控件」恢复入口
- Tauri capability 已授权 widget 窗口使用默认核心 API；没有新增数据库或复制日历数据
- 已知限制：置顶窗口会覆盖其他应用；默认左上位置暂未持久化；多显示器定位、置顶切换、Windows Shell/Explorer 重启恢复与真实点击验收待后续实机测试
- 验证：前端 23 项测试通过、前端生产构建通过、Rust dev-sqlite 28 项测试通过；SQLCipher 生产构建仍受缺少 Perl/C++ Build Tools 阻塞





