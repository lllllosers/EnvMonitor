# EnvMonitor · 环境监测实验管理系统

面向实验人员的本地工作台，覆盖从项目建立到检测结果归档的实验管理流程。项目进展见 [项目状态与路线](docs/PROJECT.md)。

## 快速开始

在 Windows PowerShell 中进入仓库根目录。使用本机已有的 Python 3.14、uv、Node.js（20.19+ 的 20.x 或 22.12+）和 npm。M0-B 不依赖 PostgreSQL。

```powershell
.\scripts\envmonitor.ps1 Setup
.\scripts\envmonitor.ps1 Dev
```

`Setup` 首次执行或锁文件变动后执行，会在项目内创建 `backend/.venv` 并按锁文件准备依赖。打开 [开发工作台](http://127.0.0.1:5176/)，点击「进入演示工作台」。演示可搜索和筛选项目、模拟新建、查看详情标签页。新建项目保存在前端内存，刷新页面后清除。

在启动脚本所在 PowerShell 窗口按 **Ctrl+C** 停止。关闭浏览器只关闭页面。如果本机会话限制脚本执行，可以使用 `powershell -ExecutionPolicy Bypass -File .\scripts\envmonitor.ps1 Dev`，对其他操作替换末尾命令即可。

## 检查、构建和统一运行

```powershell
.\scripts\envmonitor.ps1 Check
.\scripts\envmonitor.ps1 Build
.\scripts\envmonitor.ps1 Serve
```

`Check` 执行 pytest 和前端类型检查，`Build` 在 `frontend/dist/` 生成可覆盖的前端构建。统一运行打开 [EnvMonitor](http://127.0.0.1:8088/)，同一服务提供 [API 文档](http://127.0.0.1:8088/docs)。默认只监听本机。若 8088 已占用，可用 `Serve -Port 8089` 指定空闲端口。开发 API 默认在 8765，由 Vite 代理。普通构建用于开发验证，正式版本安排见 [项目状态](docs/PROJECT.md)。

## 项目资料

- [AGENTS.md](AGENTS.md) 工程规范、授权和验证约束
- [项目状态与路线](docs/PROJECT.md) 当前阶段和后续工作
- [架构设计](docs/ARCHITECTURE.md) 服务结构和重要技术决策
- [业务需求](docs/REQUIREMENTS.md) 已确认规则和待确认事项
