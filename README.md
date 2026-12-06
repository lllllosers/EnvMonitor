# EnvMonitor · 环境监测实验管理系统

本机实验工作台。当前提供账号登录、基础项目管理、个人资料和公共基础资料，阶段状态见 [项目路线](docs/PROJECT.md)。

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

下列迁移命令用于首次配置的空库。已有开发库的 M1-B 升级步骤见 [迁移与恢复](#迁移与恢复)。

```powershell
.\scripts\envmonitor.ps1 ConfigureDb -Database Dev
.\scripts\envmonitor.ps1 ConfigureDb -Database Test
.\scripts\envmonitor.ps1 Migrate -Database Test
.\scripts\envmonitor.ps1 Check -Integration
.\scripts\envmonitor.ps1 Migrate -Database Dev
.\scripts\envmonitor.ps1 InitAdmin -Database Dev
```

`ConfigureDb` 在本机终端隐藏输入专用数据库密码，验证通过后保存在仓库根目录的 `database.dev.local` 或 `database.test.local`。这些文件包含本机密码，已由 Git 忽略。软件管理员密码在 `InitAdmin` 时另行设置，长度为 8 至 256 个字符，重复初始化会拒绝覆盖。用于浏览器验收的虚拟账号可通过 `InitAdmin -Database Test` 在测试库单独创建。

迁移仅接受对应的 PostgreSQL 17 专用数据库和账号。首次迁移采用事务，失败后先解决冲突再重试。同一目标重复执行会检查并保留已完成的迁移。已有需保留数据的数据库在执行未来迁移前，按对应任务检查备份与恢复方案。

## 修改或重置软件密码

登录后打开右上角用户菜单，选择「修改密码」，输入原密码、新密码和确认密码。忘记管理员原密码时，由有专用数据库访问权限的人员在本机运行：

```powershell
.\scripts\envmonitor.ps1 ResetPassword -Database Dev
```

按提示输入目标管理员用户名及两次新密码，密码输入会隐藏。修改和重置均要求 8 至 256 个字符，成功后退出该账号的全部会话，请用新密码重新登录。操作仅更新软件账号密码，保留账号、角色、项目与历史记录。

## 启动与停止

| 用途 | PowerShell 命令 | 访问入口 |
| --- | --- | --- |
| 前后端开发 | `.\scripts\envmonitor.ps1 Dev` | [开发工作台](http://127.0.0.1:5176/) |
| 静态构建与统一运行 | 先执行 `.\scripts\envmonitor.ps1 Build`，再执行 `.\scripts\envmonitor.ps1 Serve` | [统一 Web](http://127.0.0.1:8088/) · [API 文档](http://127.0.0.1:8088/docs) |
| 桌面启动控制台 | 完成 Build 后执行 `.\scripts\envmonitor.ps1 Console` | 点击「启动服务」，就绪后自动打开浏览器 |

脚本模式在启动窗口按 **Ctrl+C** 停止。控制台提供启动、停止、重启、打开实验工作台和复制地址。关闭控制台会停止其管理的 Web 服务，关闭浏览器只关闭页面。每个工作区同时运行一个控制台和一个 Web 服务。若 8088 被其他程序占用，`Serve` 和 `Console` 可指定 `-Port 8089` 或其他空闲端口。运行默认选择开发库，使用 `-Database Test` 可在测试库操作虚拟项目。

控制台的「检查数据库」会显示配置、连接、初始化和迁移版本状态。「查看运行日志」可打开近期运行记录并复制或导出。日志在 Git 忽略的 `runtime/` 中轮换，保留当前文件和上一份文件，每份最多 256 KiB。

### 手机访问与运行版本

M1-E 当前获准用于本机访问。正式启用局域网前须完成 R08-01 诊断接口整改及局域网安全验收。相关事项见 [项目状态](docs/PROJECT.md#m1-f-人工体验与待整改事项)。

控制台默认「仅本机访问」。在受控网络体验虚拟数据时，选择「局域网访问」，核对实际网卡，再点击「应用模式」。切换时会提示重启。启动后仍可从本机访问。手机连接同一受控网络后，可打开控制台显示的局域网地址或扫描仅含地址的二维码。网卡断开或地址失效时，控制台恢复本机访问。

**局域网 HTTP 未加密。** 用户名、密码、会话和资料可能被同网络其他设备读取。当前仅用于受控网络的虚拟数据体验。正式使用真实资料前需确定可信 HTTPS 或其他加密访问方式。Windows 防火墙阻断时，由有权限的人员为 Web TCP 端口设置专用网络、本地子网范围的入站规则。PostgreSQL 5432 无需开放。

「检查本地更新」和网页用户菜单中的「关于 EnvMonitor」分别显示已加载的后端、实际提供的前端、本地源码及数据库版本。带未提交修改的版本会明确标记。

若本机会话限制脚本执行，可使用 `powershell -ExecutionPolicy Bypass -File .\scripts\envmonitor.ps1 Dev`，对其他操作替换末尾命令即可。

## 个人资料和基础资料

从右上角用户菜单进入「个人资料」。可填写姓名、人员编号、所属科室及岗位，并选用常用指标。「加入常用五项」在已有选择上补充启用的推荐项。

从主导航进入「基础资料」，查看监测点位、科室、指标、检测方法、分瓶组合和设备。点位按水样类别和原编号显示完整代码，例如污水编号 01 显示 FS01。表格可按名称、编号、完整代码、地区、类别或状态查询，详细位置和评价资料从「详情」查看。旧版批量粘贴可带标准表头或直接粘贴数据，数据行按水样类别、点位编号、点位名称及可选备注排列，空备注列可省略。扩展格式从导入对话框复制表头，保留空列。Excel 中先将编号设为文本，修正预览中列出的冲突后再导入。

地下水点位可点击「填入 GB/T 14848—2017」，并选择Ⅰ类至Ⅴ类、待确认或留空，也可输入特殊目标。采用其他评价依据时可按实际业务填写目标。已有目标文字在编辑和批量导入时仍可保留。采用该标准的点位详情可打开官方资料。

指标页可直接标记常用项并切换「我的常用指标」。方法详情展示已登记的适用水样类别、适用范围和原文链接，正式新版用「新增版本」登记。分瓶组合从页面按需应用模板，已有组合及其启停状态会保留。待新建模板所需的默认指标如果已更名、停用或缺失，可根据提示核对原指标，或手动建立所需组合。设备类别筛选来自台账，可在新增时填写新类别或使用 V1850 快捷填充。

管理员可删除没有引用的误录资料，操作需要确认且不可撤销。已有引用的资料、系统初始化指标、默认方法和系统模板生成的分瓶组合请使用停用。停用记录仍可检索，删除操作保留审计。

## 项目管理和样品接收

「项目管理」按业务年度、项目分类和具体项目组织，可切换普通列表。管理员从「管理项目分类」维护分类。可在目录中直接新建，或从项目详情复制基本设置，再填写新名称和周期。项目创建者或管理员可在核对影响后撤销误建项目，已有有效任务或样品时须先处理关联业务。

从具体项目进入「接收样品」。先填写本批公共信息，再录入编号及瓶数，最后核对并整批接收。Excel 支持单列编号、编号和瓶数及扩展表头。长数字及前导零应在 Excel 中设为文本。点位使用完整代码，拟检指标按目录名称用「、」分隔。扩展列空白继承公共信息，采样日期、点位、组合、指标和备注可填「留空」。单独接收时间的日期与时分可包含时区，未指定时按北京时间读取。

清单支持批量修改和拆出不同安排的物理瓶。整批最多 1000 瓶。业务显示将英文字母统一为大写，详情保留原始文本及内部瓶序号。内部序号用于区分系统记录。提交前核对辅助识别结果，同编号确认确为不同物理瓶后再接收。资料发生冲突时，清单会保留并重新显示核对结果。

调整公共默认值会更新继承该字段的瓶。需要主动应用公共值时，返回公共信息，勾选字段后选择全部记录、所选记录或仅未单独指定记录，并核对页面列出的实际变化瓶数。关键资料或识别结果变化后，受影响的瓶需据新资料重新核对。可在录入清单通过「资料核对」确认已检查的瓶。

接收可分多批进行。在项目「接收批次」一次更新交接清单，或确认整批样品资料。项目样品列表也可核对所选物理瓶。自动识别不计为人工核对。全局「样品总库」提供跨项目查询、分组、物理瓶和历史追溯。项目内纠错和取消须填写原因，取消后可通过历史筛选查询。

## 检测任务和个人工作范围

在项目「检测任务」中可按编号或分瓶组合跨页选择物理瓶。按接收拟检生成，或明确选择补充和追加指标并记录原因。一次可安排最多 10000 项，可为同一指标批量选法、统一分配负责人并分页调整。提交时复核预览，已有任务会跳过，已取消任务需从详情恢复。

全局「检测任务」默认显示分配给本人的任务，也可浏览全部或待分配任务并按项目、年度、指标、方法等条件筛选。工作台按指标显示本人的未取消任务量。管理员可跨人员分配，实验人员可认领未分配任务和管理本人任务。

在项目内核对已登记的个人任务后，点击「确认个人工作范围」。后续接收、追加和涉及本人分配的任务变动会提示重新核对。个人范围确认仅记录本人当前承担的任务，项目状态由用户手工维护。

## 滚动体验期间验证

稳定体验服务使用 `frontend/dist`。同时开发时使用独立输出，保留稳定服务的源码进程和前端资源。可在仓库根目录构建到 Git 忽略的运行目录。

```powershell
npm.cmd --prefix frontend run build -- --outDir ../runtime/m1e-verify/dist --emptyOutDir
```

浏览器验证使用独立构建和 `envmonitor_test` 临时 schema。可运行隔离控制台验证回环和受控局域网。验证实例各自使用独立的实例锁。`$envMonitorValidationSchema` 为预先在测试库建立并迁移的 schema 名，由 `m1e_` 加 32 位小写十六进制字符组成。

```powershell
.\scripts\envmonitor.ps1 Console -Database Test -Port 18088 -ValidationBuild runtime/m1e-verify/dist -ValidationSchema $envMonitorValidationSchema
```

## 迁移与恢复

M1-E 已部署到本机 `127.0.0.1:8088`，使用 `20261205_05`。部署及验收状态见[项目状态](docs/PROJECT.md#m1-e-移动端个人局域网及运行管理)。

「备份数据库」复用本机专用凭据，使用 PostgreSQL 17 在 Web 运行期间创建并验证归档。开发库归档和 `.dump.sha256` 保存到 `%LOCALAPPDATA%\EnvMonitor\Backups`，测试库使用其 `Test` 子目录。「打开备份目录」可定位文件。

已放行版本的更新步骤为停止旧 Web，必要时备份，再**完整退出旧控制台**。核准迁移后执行 `Migrate -Database Dev`，随后执行 `Build`，重新打开 `Console -Database Dev` 并启动。在控制台或网页核对运行后端、前端和数据库版本后再使用工作台。控制台内的「重启服务」继续使用原 Python 进程。

仍在使用旧控制台时可通过下列命令备份。选择工作区外的新文件路径。命令会提示输入专用数据库密码。

```powershell
$envMonitorBackupFile = Read-Host '输入工作区外的备份文件完整路径'
pg_dump -h 127.0.0.1 -p 5432 -U envmonitor_dev -W -Fc -f $envMonitorBackupFile envmonitor_dev
pg_restore -l $envMonitorBackupFile
pg_restore --exit-on-error --file=NUL $envMonitorBackupFile
Get-FileHash -Algorithm SHA256 $envMonitorBackupFile
```

确认每个命令成功后再继续。若事务内的迁移失败，先核对数据库健康状态及迁移记录，解决问题后重试。若需要回到迁移前数据，由负责人准备经授权的空白恢复目标及专用账号。以下命令用于恢复演练，成功后核对版本、用户、项目及审计。实际切换由负责人另行放行，应用源码应与恢复的数据库版本匹配，目标仍须满足专用库及账号检查。

```powershell
$envMonitorRestoreDb = Read-Host '输入获授权的空白恢复数据库名称'
$envMonitorRestoreRole = Read-Host '输入该库的专用恢复账号'
pg_restore -h 127.0.0.1 -p 5432 -U $envMonitorRestoreRole -W --single-transaction --exit-on-error --no-owner --no-privileges -d $envMonitorRestoreDb $envMonitorBackupFile
```

## 检查与项目资料

`Check` 执行后端基础测试和前端类型检查。`Check -Integration` 额外在 `envmonitor_test` 的临时 schema 中验证迁移、账号、项目、基础资料及业务访问保护，使用 PATH 中 PostgreSQL 17 的 `pg_dump` 和 `pg_restore` 验证迁移前虚拟数据的备份及恢复，结束后清理隔离 schema。`Build` 在 `frontend/dist/` 生成可覆盖的开发验证产物。

- [AGENTS.md](AGENTS.md) 工程规范、授权和验证约束
- [项目状态与路线](docs/PROJECT.md) 阶段、评审及验收状态
- [架构设计](docs/ARCHITECTURE.md) 数据、会话和运行管理
- [业务需求](docs/REQUIREMENTS.md) 已确认规则与待确认事项
