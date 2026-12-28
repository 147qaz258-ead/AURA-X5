# Personal Timeline 运行目录约定

项目根目录：`E:\C_Projects\日历`

所有项目运行时文件统一收纳在根目录下的 `.runtime/`，该目录已加入 `.gitignore`，不会进入源码提交。

| 目录 | 用途 |
|---|---|
| `.runtime/app/` | 正式桌面程序、雷达运行资源、应用更新备份 |
| `.runtime/data/` | 加密日历数据库 `timeline.db`、雷达数据库 `radar/radar_dev.sqlite3`、截图、日志、WebView2 用户配置 |
| `.runtime/build/` | Cargo 编译缓存、Release EXE、NSIS/MSI 安装包 |
| `.runtime/toolchain/StrawberryPerl/` | 项目专用 SQLCipher/OpenSSL 构建工具 |
| `.runtime/backups/` | 迁移前数据快照、旧 WebView2 配置和历史备份 |

Windows WebView2 默认位置 `%LOCALAPPDATA%\\com.personal.timeline\\EBWebView` 保留为目录联接，实际数据位于 `.runtime/data/WebView2/EBWebView`。旧的 E 盘 WebView2 副本另存于迁移备份，不与当前配置混合。

构建脚本根据项目根目录定位 `.runtime/build` 和 `.runtime/toolchain/StrawberryPerl`；正式应用、日志、日历数据库、雷达数据库及应用内更新均使用 `.runtime` 下的路径。

MSVC、Windows SDK、Node.js、Rust 等系统级开发环境仍由系统统一管理，不复制进项目目录。任何清理操作不得自动删除 `.runtime/backups/` 中的用户数据备份。

日常正式构建与部署：

```powershell
.\scripts\build-windows.ps1 -Deploy
```
