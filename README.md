# 校园物品代领平台后端

这是校园物品代领平台的后端，提供注册登录、发单和接单、履约凭证、累计接单金额、信誉评价及订单申诉接口。`backend.zip` 包含后端代码、依赖清单、测试和接口文档。用内存模式可以单独演示，需要用小组的课程数据时再解压独立的 MySQL 数据包。

## 解压后先跑内存演示

1. 解压 `backend.zip`，确认已安装 Python 3.12 或更新版本。在包含 `README.md` 和 `run.py` 的 `backend` 目录打开 PowerShell。
2. 执行下面的命令。启动脚本会按需创建 `.venv` 并安装依赖，首次安装需要联网。

   ```powershell
   $env:APP_STORAGE = 'memory'
   $env:DEMO_MODE = 'true'
   .\start.ps1
   ```

3. 保持启动窗口运行，打开 [接口调试页](http://127.0.0.1:8000/docs)。在 `POST /api/v1/auth/login` 中用学号 `20260001`、密码 `Demo12345!` 登录，复制响应里的 `data.access_token`，填到页面顶部的 **Authorize**，即可查询任务或账户信息。
4. 想一次跑完发单、接单、上传凭证和完成订单，可以在另一个同样位于 `backend` 的 PowerShell 窗口执行 `.\.venv\Scripts\python.exe scripts/demo_flow.py`。显示 `"status": "COMPLETED"` 表示演示完成。服务器窗口按 Ctrl+C 可以停止，内存数据随服务重启而清空。

如果 PowerShell 阻止执行 `.ps1` 脚本，或者需要先单独安装依赖，可以直接运行这些命令。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

默认地址为 `http://127.0.0.1:8000`。如果 8000 端口已被占用，可以用 `.\start.ps1 -Port 8001` 或给 `run.py` 加 `--port 8001`，演示脚本也要通过 `--base-url http://127.0.0.1:8001/api/v1` 指向对应端口。

## 使用 V3.1 MySQL 数据

MySQL 模式会保存任务、账号和流水，需要 MySQL 8.0.16 或更新版本。把独立的 `ruc_campus_mysql_clean(1).zip` 解压到名为 `ruc_campus_mysql_clean(1)` 的目录，然后与 `backend` 并列放置。

```text
项目目录/
├── backend/
│   ├── README.md
│   └── run.py
└── ruc_campus_mysql_clean(1)/
    └── ruc_campus_mysql/
        ├── import_mysql.sql
        ├── verify_mysql.sql
        └── images/
```

如果解压到了其他位置，在启动前把 `RUC_DATASET_DIR` 设为包含 `import_mysql.sql` 和 `images` 的目录。随后启动 MySQL 服务，在 `backend` 目录打开 PowerShell。应用账号与 MySQL 服务端账号分别管理。

```powershell
if (-not (Test-Path .\.venv\Scripts\python.exe)) { py -3 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:APP_STORAGE = 'mysql'
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3306'
$env:MYSQL_DATABASE = 'ruc_campus'
$env:MYSQL_USER = Read-Host 'MySQL 用户名'
$secret = Read-Host 'MySQL 密码' -AsSecureString
$env:MYSQL_PASSWORD = ([System.Net.NetworkCredential]::new('', $secret)).Password
```

- **首次导入**用 `.\.venv\Scripts\python.exe scripts/setup_mysql.py --import-data`。选一个尚未导入的库名，脚本会按需创建数据库并导入数据。
- **已通过 Workbench 导入**用 `.\.venv\Scripts\python.exe scripts/setup_mysql.py`。脚本只应用后端迁移，迁移账号需要建表、改表、更新视图和写入权限。

完成相应步骤后，继续在同一个窗口启动后端。

```powershell
.\.venv\Scripts\python.exe run.py
```

在 `http://127.0.0.1:8000/health` 检查是否返回 `storage: mysql` 和 `persistent: true`。打开 `http://127.0.0.1:8000/docs` 调试接口。登录使用数据包 README 提供的应用账号。课程账号可以直接发布委托。

原任务数据的最晚截止时间为北京时间 2026-12-05 05:55:30。超过该时间后，默认大厅没有可抢的历史订单。用 `GET /api/v1/tasks?status=COMPLETED` 浏览完成记录，或用新任务跑流程。另开终端运行以下命令，可在当前连接的数据库中创建并完成一条演示任务。

```powershell
.\.venv\Scripts\python.exe scripts/demo_flow.py --dataset
```

数据库改动、并发策略和测试方法见 [MySQL 对接说明](docs/DATABASE_HANDOFF.md)。

## 内存演示账号

默认 `DEMO_MODE=true`。

| 身份 | 登录 username | 密码 | 初始数据 |
| --- | --- | --- | --- |
| 学生甲 | 20260001 | Demo12345! | 预置一条待接委托 |
| 学生乙 | 20260002 | Demo12345! | 累计接单金额 0，信誉 100 |
| 学生丙 | 20260003 | Demo12345! | 累计接单金额 0，信誉 100 |
| 管理员 | admin | Admin12345! | 登录时 role 填 admin |

演示地点及坐标均为虚构联调数据。普通新注册账户的累计接单金额为 0、信誉为 100。

关闭演示数据及覆盖管理员：

```powershell
$env:DEMO_MODE = 'false'
$env:ADMIN_USERNAME = 'your_admin'
$env:ADMIN_PASSWORD = 'replace_with_your_password'
.\.venv\Scripts\python.exe run.py
```

管理员账号、密码必须同时设置，密码至少 8 位。关闭演示后无预置地点，需接入数据库或在测试中注入数据。`.env.example` 只说明变量，不会自动加载。

## 已实现

- 普通学生注册，学生及管理员登录，8 小时 Bearer 会话，注销与权限校验；密码 PBKDF2 哈希，服务端仅保存令牌摘要。
- 地点名称/别名搜索、领取地点的有效待接任务计数，可直接供前端地图使用；没有接地图厂商服务。
- 任务分页、关键词/地点/状态筛选、报酬排序、个人任务及接单历史。
- 发布多物品委托、接单前追加报酬、禁止自接单及重复有效接单。
- 领取、凭证上传、送达、委托人确认；完成后，该单报酬计入接单人累计金额，并记录信誉分变化。
- 领取前退出：保留历史并重新开放、扣退出者 5 分；未过期的已接任务被委托人取消时给委托人扣 5 分。
- 发布者可以撤销未领取、未过期的本次接单，使任务重新开放，原报酬保留。
- 新注册提交联系方式。本次接单有效期间，双方可申请查看对方的联系方式，对方同意后才能查看。接单详情提供接单人姓名、信誉分和完成单数。
- 启动时和每 30 秒自动清理到期未领取的任务。取物后继续送达和确认收货，换人、取消和退出均被禁止。
- 累计接单金额只统计成功完成的订单。信誉分由评价及接单记录汇总，供双方参考。
- V3.0 单向评价：仅委托人评价成功接单，每次接单一次；好评 +1、中评 0、差评 -3，完成 +2。
- 管理员账号关联一条学生档案，用同一账号发单、接单和使用其他订单功能。联系方式存入关联的学生档案。
- MySQL 迁移会创建管理员与学生的关联表。使用 MySQL 的同一组环境变量运行 `scripts/provision_admins.py`，从标准输入读取包含 `username`、`password_hash`、`contact` 的 JSON 数组。传入空数组 `[]` 可为已有管理员补齐关联档案。
- 订单申诉由发布者或接过该单的人提交。管理员可在申诉管理台处理自己未参与的订单申诉，并记录处理意见。
- 物品图及领取/交付凭证，最多 5 MB，PNG/JPEG/WebP 文件头检查；交付凭证仅当事人可读取。
- 可选 30 分钟领取时间片，按 UTC+8 校验日期与领取窗口。时间片之外不能领取。
- 所有受保护业务写接口要求 `Idempotency-Key`；重复请求复用结果，同键不同参数返回 409。

## 前端对接

详见 [接口说明](docs/API.md)，也可以把 [OpenAPI 规范](docs/openapi.json) 导入接口工具。固定前缀 `/api/v1`。

登录：

```http
POST /api/v1/auth/login
Content-Type: application/json

{"username":"20260001","password":"Demo12345!","role":"student"}
```

返回 `data.access_token`。后续接口带 `Authorization: Bearer <token>`，业务写接口额外带 `Idempotency-Key: <UUID>`。同一操作网络重试保留同一个键，新的用户操作换新键。操作者身份由令牌确定，任务状态由后端维护。

默认允许 `localhost` 与 `127.0.0.1` 的 5173、3000 前端端口跨域。其他地址通过 `CORS_ORIGINS` 配置，以逗号分隔。成功统一返回 `{"data": ...}`，错误返回 `{"error":{"code":"...","message":"..."}}`。

图片读取也需要 Authorization，前端用带令牌的 fetch 获取 Blob 后再生成图片 URL，不能直接把私有凭证地址放到无鉴权的 `<img src>`。上传 `multipart/form-data` 时让浏览器自动生成 Content-Type 边界。

## 验证与演示

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/export_openapi.py
```

启动服务器后，在另一个终端运行：

```powershell
.\.venv\Scripts\python.exe scripts/demo_flow.py
```

演示脚本使用真实 HTTP 请求执行登录、发单、接单、领取、图片上传、送达、重复确认和评价，会改变当前内存里的模拟数据。重启服务器恢复初始数据。

默认测试覆盖内存模式的任务、累计接单金额、信誉和申诉流程。MySQL 集成测试需要新导入的测试库，验证两套实例同时抢单、确认完成中途回滚、应用重启后重试以及历史数据兼容性。

## 业务规则边界

`app/main.py` 提供 HTTP 接口，`app/schemas.py` 定义输入，`app/service.py` 实现业务，`app/storage.py` 和 `app/mysql_store.py` 分别提供两种存储方式。

文档尚待统一的部分保守处理：

- 采用 V3.0 的好/中/差单向评价，暂未实现早期方案的五星双向互评。
- 已领取任务保留履约状态，迟到交付可以记录。实物纠纷的处理规则仍待明确。
- 同一人对同一订单已有待处理申诉时阻止重复提交。已审核的申诉保留供查询。
- 订单报酬和累计接单金额使用整数。校园统一身份认证、Agent、地图路线规划仍待开发。

实现所用框架接口参考 [FastAPI 官方测试文档](https://fastapi.tiangolo.com/tutorial/testing/) 和 [依赖注入文档](https://fastapi.tiangolo.com/tutorial/dependencies/)。
