# V3.1 MySQL 对接说明

启动和导入命令见 [README](../README.md)。`scripts/setup_mysql.py --import-data` 在空库执行数据包的 SQL，再应用后端迁移。已导入 V3.1 的库只需执行迁移。课程数据位于原有 17 张关系表，应用按需查询并在 MySQL 事务中写入改动的行。

| 适配点 | 处理方式 |
| --- | --- |
| 历史时间 | DATETIME 以北京时间保存，读出时转换为带时区时间。迁移为 DATETIME(6)，保留新请求的小数秒精度。 |
| 历史物品数量 | V3.1 每条 Item 没有数量字段。迁移添加 `quantity`，已有行默认为 1，新任务保留用户填写的数量。`ItemPackageCount` 按数量汇总件数。 |
| 累计金额 | 从已完成的 `TaskAcceptance` 和 `Task.reward` 汇总。继续使用 `one_success` 索引保证每个订单只有一次成功接单。 |
| 订单申诉 | `Appeal.task_id` 关联订单。可定位订单的旧申诉保留，原待补偿状态映射为已通过。 |
| 历史图片 | `Image.file_path` 保存原数据包路径，接口发出统一的带鉴权图片地址。新上传的图片字节保存在 `BackendImageBlob`。 |
| 登录 | 验证数据包 PBKDF2-SHA256 的十六进制盐值，保留内存原型旧哈希读法。 |
| 发布者撤销接单 | 扩展 `TaskAcceptance.end_type` 约束，允许 `PUBLISHER_RELEASE`。原有效接单唯一索引继续约束新接单。 |
| 联系方式 | `BackendStudentContact` 保存登记的联系方式，`BackendContactRequest` 按接单 ID 和申请人保存申请及答复。已部署的库可运行 `scripts/setup_mysql.py` 补建申请表。 |

其余后端表保存会话、幂等请求及响应、可选领取时间片和写入锁。迁移对同一套 V3.1 表可以重复执行。初次导入已存在业务对象的库会被拒绝。MySQL 的 DDL 会隐式提交，首次迁移应安排在应用停止写入时执行。

后台超时处理与管理员手动处理共用同一事务规则。到期且未取物的任务进入 `EXPIRED`，委托与接单记录在同一事务结束。

一次业务写入使用一个 MySQL 事务。应用先锁定 `BackendWriteLock` 的固定记录，再读取业务状态。任务、信誉和幂等响应一起提交。数据库保留原包的有效接单和成功接单唯一索引。两个后端进程连接同一库会使用同一个写锁，适合课程数据规模。写入吞吐受全局锁和逐请求建连接影响，面向更大流量时可以改成任务与学生粒度的行锁和连接池。通过后端接口执行并发写入，以保持状态和累计金额规则一致。MySQL 行锁行为见 [官方锁定读取文档](https://dev.mysql.com/doc/refman/8.0/en/innodb-locking-reads.html)。

空库使用 `scripts/setup_mysql.py --import-data`。部署库移除 `Transaction`、`CurrencyLedger`、`StudentAccount`、`AppealCredit` 和 `BackendAppealDecision`。旧资金或信誉申诉如果无法回溯到订单，将从部署库移除。旧信誉变动保留在 `CreditLedger`。课程数据包维持原始结构作为导入源，其中的 `verify_mysql.sql` 针对原始库。

升级已有库时先备份并停止旧服务写入，再运行 `scripts/setup_mysql.py --remove-legacy-wallet`。该命令会删除旧钱包表和欠缺订单关联的旧申诉。MySQL DDL 会分别提交，允许以同一命令继续执行未完成的迁移。

在一个新导入的独立测试库运行集成用例。用例会创建、完成任务并新增订单申诉和凭证。

```powershell
$env:APP_STORAGE = 'mysql'
$env:MYSQL_DATABASE = 'ruc_campus_integration'
.\.venv\Scripts\python.exe scripts/setup_mysql.py --import-data
$env:RUN_MYSQL_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest tests/test_mysql_integration.py -q
Remove-Item Env:RUN_MYSQL_TESTS
```
