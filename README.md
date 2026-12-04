# EnvMonitor · 环境监测实验管理系统

本机实验工作台。当前提供账号登录、工作台与基础项目管理，阶段状态见 [项目路线](docs/PROJECT.md)。

## 首次配置

在 Windows PowerShell 中进入仓库根目录。需要本机 Python 3.14（控制台使用 Tkinter）、uv、Node.js 20.19+ 的 20.x 或 22.12+、npm，以及正在运行的本机 PostgreSQL 17。应用默认连接 `127.0.0.1:5432`。

```powershell
.\scripts\envmonitor.ps1 Setup
```

首次准备数据库时，由持有数据库管理权限的负责人运行 `psql -X -h 127.0.0.1 -p 5432 -U postgres -d postgres -W`，并在终端提示中输入现有密码。以下命令适用于全新专用数据库。两个 `\password` 命令分别为两个账户设置不同的密码，已有账户和数据库时先核对用途和所有者。

```sql
CREATE ROLE envmonitor_dev LOGIN;
CREATE ROLE envmonitor_test LOGIN;
\password envmonitor_dev
\password envmonitor_test
CREATE DATABASE envmonitor_dev OWNER envmonitor_dev;
CREATE DATABASE envmonitor_test OWNER envmonitor_test;
REVOKE CONNECT ON DATABASE envmonitor_dev, envmonitor_test FROM PUBLIC;
\q
```

执行 `psql -X -h 127.0.0.1 -U envmonitor_test -d envmonitor_test -W -c "SELECT current_database(), current_user;"` 验证测试连接，开发连接同理。

```powershell
.\scripts\envmonitor.ps1 ConfigureDb -Database Dev
.\scripts\envmonitor.ps1 ConfigureDb -Database Test
.\scripts\envmonitor.ps1 Migrate -Database Test
.\scripts\envmonitor.ps1 Check -Integration
.\scripts\envmonitor.ps1 Migrate -Database Dev
.\scripts\envmonitor.ps1 InitAdmin -Database Dev
```

`ConfigureDb` 在本机终端隐藏输入专用数据库密码，验证通过后保存在仓库根目录的 `database.dev.local` 或 `database.test.local`。这些文件包含本机密码，已由 Git 忽略。管理员密码在 `InitAdmin` 时另行设置，至少 12 个字符，重复初始化会拒绝覆盖。用于浏览器验收的虚拟账号可通过 `InitAdmin -Database Test` 在测试库单独创建。

迁移仅接受对应的 PostgreSQL 17 专用数据库和账号。首次迁移采用事务，失败后先解决冲突再重试。同一目标重复执行会检查并保留已完成的迁移。已有需保留数据的数据库在执行未来迁移前，按对应任务检查备份与恢复方案。

## 启动与停止

| 用途 | PowerShell 命令 | 访问入口 |
| --- | --- | --- |
| 前后端开发 | `.\scripts\envmonitor.ps1 Dev` | [开发工作台](http://127.0.0.1:5176/) |
| 静态构建与统一运行 | 先执行 `.\scripts\envmonitor.ps1 Build`，再执行 `.\scripts\envmonitor.ps1 Serve` | [统一 Web](http://127.0.0.1:8088/) · [API 文档](http://127.0.0.1:8088/docs) |
| 桌面启动控制台 | 完成 Build 后执行 `.\scripts\envmonitor.ps1 Console` | 点击「启动服务」，就绪后自动打开浏览器 |

脚本模式在启动窗口按 **Ctrl+C** 停止。控制台可点击「停止服务」，关闭控制台会停止自身管理的服务。关闭浏览器只关闭页面。若 8088 已占用，`Serve` 和 `Console` 可指定 `-Port 8089` 或其他空闲端口。运行默认选择开发库，使用 `-Database Test` 可在测试库操作虚拟项目。

若本机会话限制脚本执行，可使用 `powershell -ExecutionPolicy Bypass -File .\scripts\envmonitor.ps1 Dev`，对其他操作替换末尾命令即可。

## 检查与项目资料

`Check` 执行后端基础测试和前端类型检查，`Check -Integration` 额外在 `envmonitor_test` 中创建临时测试 schema，验证初始迁移、失败恢复、登录和项目事务，结束后清理测试 schema。`Build` 在 `frontend/dist/` 生成可覆盖的开发验证产物。

- [AGENTS.md](AGENTS.md) 工程规范、授权和验证约束
- [项目状态与路线](docs/PROJECT.md) 阶段、评审及验收状态
- [架构设计](docs/ARCHITECTURE.md) 数据、会话和运行管理
- [业务需求](docs/REQUIREMENTS.md) 已确认规则与待确认事项
