# Personal Timeline

Personal Timeline 是一个 Windows 11 桌面端个人时间记忆应用。它以独立日历窗口为主界面，记录活动窗口时间骨架，并按隐私规则截取当前活动窗口；截图加密保留七天，由可替换的视觉模型生成有证据引用的事件。桌面快捷控件作为可选辅助入口，不再默认覆盖桌面。

## 产品文档

- [PRD.md](./PRD.md)：当前产品需求扩展版，包含 12 个功能模块、122 项需求、优先级、核心用户流程、验收标准和版本路线图。
- [Personal_Timeline_Calendar_PRD_V1.0.docx](./Personal_Timeline_Calendar_PRD_V1.0.docx)：项目原始产品需求文档。
- [Personal_Timeline_UIUX_Design_Spec_V1.0.docx](./Personal_Timeline_UIUX_Design_Spec_V1.0.docx)：项目原始 UI/UX 设计规格。
- [FEATURE_BACKLOG.md](./FEATURE_BACKLOG.md)：基于 PRD 拆分的 122 项开发任务、技术路径、依赖和验收测试。

## 技术栈

- Tauri 2、React 19、TypeScript、Rust
- SQLCipher 全库加密、FTS5 本地检索
- `PRAGMA user_version` 版本化数据库迁移（当前 schema v6）；迁移 0002–0004 处理 UTC 时间、事件 Markdown 正文和 FTS5 正文索引，迁移 0005 建立机会雷达关联，迁移 0006 将每个机会收敛为一条活动日历记录
- 事件起止时间保存 UTC instant，按系统本地时区查询和展示；历史记录保留旧字段兼容
- Tauri 命令统一返回结构化 API 错误（`code` / `message` / `retryable`）；前端统一归一化桌面调用与浏览器演示 fallback 的错误
- React 主界面按职责拆分为日历、日面板、事件详情、搜索、补记、设置和引导组件；键盘快捷键由 `useKeyboardShortcuts` 管理
- AES-256-GCM 截图文件加密，主密钥与模型 API Key 保存到 Windows Credential Manager
- 主显示器 WorkerW 交互层（兼容模式）、可配置全局激活快捷键、Esc 返回桌面
- OpenAI Responses / OpenAI-compatible 多模态模型适配
- FTS5 本地关键词搜索；语义搜索仅在用户主动触发后发送最多 40 条本地候选摘要
- 赛事计划从 `src-tauri/resources/competition_seed.json` 幂等导入 32 条完整资料；事件详情使用通用 Markdown 正文保存，内容也参与本地全文检索。
- 全球机器人与 AI 机会雷达作为独立模块位于 `radar-engine/`，覆盖赛事、黑客松、展会、论坛、路演、孵化、开源与实习；使用独立开发数据库，不写入 `timeline.db`。

## 全球机会雷达（独立模块）

机会雷达代码、来源配置、独立数据存储和本地仪表盘位于 [radar-engine/README.md](./radar-engine/README.md)。它只采集公开页面，保留证据链接，所有机会默认待人工核验；不会修改 Personal Timeline 的 SQLCipher 数据库。

Windows 启动入口：`radar-engine/scripts/start-radar.ps1`。默认本地地址：`http://127.0.0.1:8786/`。

## 启动与日常使用

Windows x64 正式版、用户数据、构建缓存和项目专用 Perl 工具链统一位于项目根目录的 `.runtime/`：正式程序 `.runtime/app/`，日历与雷达数据库、截图、日志和 WebView2 用户数据 `.runtime/data/`，构建产物 `.runtime/build/`，项目专用 Perl `.runtime/toolchain/StrawberryPerl/`。WebView2 原默认位置通过 Windows 目录联接指向项目内的数据目录。更新程序时只替换程序文件，不迁移或清空独立的数据目录。

日常使用：从 Windows「开始」菜单或直接运行 `E:\C_Projects\日历\.runtime\app\personal-timeline-wallpaper.exe` 启动 Personal Timeline；默认开机启动已开启，设置中的「开机启动」可关闭。应用启动后打开普通可拖动、可最大化并显示在任务栏中的主窗口，后台采集与系统托盘继续运行。关闭主窗口会收起到托盘，不会停止记录；右键托盘可重新打开主界面或选择退出。默认快捷键为 `Ctrl+Alt+M`（可在设置中更改）。

开发环境要求 Windows 11 x64、WebView2、Node.js 20+、Rust stable、Visual Studio C++ Build Tools 和 Perl（用于 SQLCipher vendored OpenSSL）。开发者可运行：

```powershell
npm install
npm test
npm run build
npm run tauri dev
```

`npm run tauri dev` 使用默认 SQLCipher 生产加密配置；首次启动会进入授权流程。模型密钥不会写入仓库、配置文件、数据库或日志；真实模型调用只有在用户配置 API Key 后才会发生。若缺少 Perl/构建工具，桌面程序的 SQLCipher 编译会失败；不要为了绕过构建问题而用 `dev-sqlite` 模式保存个人数据。

Windows 正式版更新使用 `npm run release:desktop`。该命令先运行前端测试，再加载 MSVC x64 环境构建 Tauri 正式版，最后调用 `scripts/deploy-windows.ps1`：备份旧程序、替换桌面程序与雷达引擎、保留 `.runtime/data/` 中的日历和雷达数据库，并通过后台健康接口验证版本及来源配置。日常改完代码后直接运行这一条命令即可，不需要手动复制文件。

## 重要边界

## 桌面快捷控件（可选）

应用启动时不会自动显示 330×184 的浮动控件。需要时可从系统托盘菜单「显示桌面控件」打开；控件支持暂停/继续记录、打开主日历、快速补记和搜索，右上角 X 用于收起。控件仍与主窗口共享同一份日程和数据库，不会创建第二套记录。

主窗口是默认工作界面；桌面快捷控件为可选的置顶辅助入口，用户可随时收起，不会再默认遮挡桌面图标或其他应用。

- 截图默认每 60 秒一次；MVP 固定只采集当前活动窗口，全部显示器采集保留到后续版本。
- Windows 安装包采用 SQLCipher 默认加密 feature；数据库、截图和 WebView2 配置存储在 `.runtime/data/`，应用程序安装在 `.runtime/app/`。
- 密码、支付和无痕窗口默认排除；暂停立即停止截图和上传。
- 锁屏/安全桌面、Windows 凭据界面以及 Personal Timeline 自身始终跳过；锁屏会及时结束当前活动会话，不把锁屏时长计入工作事件。
- 模型失败批次按指数退避，并优先重试原批次；离线期间截图只在本机排队。
- 原始截图固定保留 7 天，过期后事件与“原图已删除”证据占位仍保留。
- WorkerW 交互兼容模式只挂接主显示器，副显示器不会创建覆盖窗口；独立桌面主程序默认使用普通主窗口，不挂接 WorkerW。发布前仍需在多显示器和 100%–200% DPI 环境完成主窗口验收。
- 采集后端使用 DXGI Desktop Duplication 读取活动窗口所在显示器，处理显示器旋转后只裁剪活动窗口区域；当 DXGI 报告受保护内容被遮蔽时会直接跳过。

## 验证命令

```powershell
npm test
npm run build
cargo test --manifest-path src-tauri/Cargo.toml --no-default-features --features dev-sqlite
cargo clippy --manifest-path src-tauri/Cargo.toml --no-default-features --features dev-sqlite --all-targets -- -D warnings
```

SQLCipher 的 vendored OpenSSL 首次编译需要 `perl` 位于 PATH。没有 Perl 的机器可以用上面的 `dev-sqlite` feature 完成本地开发与测试；发布构建始终使用默认的 `sqlcipher` feature，不能以开发数据库替代。
