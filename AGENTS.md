# EnvMonitor 工程协作指令

## 规范与项目入口

- 采用 ProjectStandards v1.0.0，固定提交 `cd8f71d5d8430a437364dfaeb7113e640df3638a`。优先使用本地 `E:\gitProject\ProjectStandards`，核实 Tag 指向的提交，再执行 `git -C E:\gitProject\ProjectStandards show v1.0.0:STANDARDS.md`。备用来源为同一提交的 [STANDARDS.md](https://github.com/lllllosers/ProjectStandards/blob/cd8f71d5d8430a437364dfaeb7113e640df3638a/STANDARDS.md)。
- 默认管理等级 L2，高风险任务按通用规范提升管理强度。开始任务时核对仓库、分支、基线、工作区和适用规范。规范不可读或有实质冲突时，报告并暂停受影响的操作。
- [项目状态](docs/PROJECT.md)用于恢复工作，[需求](docs/REQUIREMENTS.md)及[架构](docs/ARCHITECTURE.md)记录已批准的业务和技术决定，[README](README.md)维护实际操作入口。

## 工作区与授权

- 唯一长期工作区为 `E:\gitProject\EnvMonitor`。额外 worktree、工作区或仓库副本须经负责人明确同意。
- `main` 为已认可的集成基线。按任务授权创建短期开发分支，使用简体中文提交说明。创建分支、提交、推送、合并、删除分支和正式发布依据对应授权执行。
- Python、Node.js、PostgreSQL、系统软件及全局工具链的安装或升级一律由负责人手动执行。Codex 不得修改系统环境变量和全局配置。
- Python 基线为本机 **3.14**，在项目独立虚拟环境使用。采用已安装的兼容工具链，在发现明确兼容性阻断后再请负责人决定是否调整。
- 缺少必要软件时，向负责人提供软件名称及建议版本、必要性、官方下载地址、安装步骤及选项、安装后的检查方式。
- 项目内虚拟环境创建、pip 或其他已安装依赖工具的局部依赖安装、npm 局部依赖安装、测试和构建可按批准的任务范围执行。

## 实施与验证

- 投产前只使用人工构造的虚拟数据。Public 仓库禁止提交真实监测数据、真实业务模板、敏感文件或凭据。
- 默认仅在本机运行。数据库操作限于负责人授权的 EnvMonitor 专用库和账户。迁移与关键数据完整性任务按 L3 在测试库隔离验证。禁止修改现有 PostgreSQL 服务及全局配置、其他项目数据库和账户。
- 源码分为 `backend/`、`frontend/`，操作入口为 `scripts/envmonitor.ps1`。依赖、运行数据和生成物采用各自独立的目录或路径。
- 按任务执行后端测试、前端类型检查、构建和实际浏览器验证，命令见 [README](README.md)。同步受影响的正式文档，清理本次无用临时文件，区分开发验证、独立审查、人工验收和正式发布。

日常开发通过源码和脚本运行，提交保存源码成果。开发构建覆盖固定输出目录。正式打包、发布及归档由负责人按需授权，运行管理按 [架构设计](docs/ARCHITECTURE.md) 分阶段实现。
