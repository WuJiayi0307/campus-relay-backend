# 前端接口约定

服务默认地址 `http://127.0.0.1:8000`，前缀 `/api/v1`。除健康检查、注册、登录与接口文档外都需要 Bearer 令牌。交互调试入口 `/docs`。

## 通用格式

成功：`{"data": ...}`。

分页：`{"data":{"items":[],"total":0,"offset":0,"limit":20}}`，`offset ≥ 0`，`1 ≤ limit ≤ 100`。

失败：`{"error":{"code":"TASK_UNAVAILABLE","message":"任务已被接走或已失效"}}`。参数错误额外包含 `error.details`，不回显原请求密码。HTTP 状态：401 未登录或令牌失效，403 无权操作，404 不存在，409 业务冲突，413 图片过大，422 参数错误。

受保护的业务 POST 请求都必须包含 `Idempotency-Key`，长度 8–128，允许字母、数字、点、下划线、冒号、连字符，推荐 UUID。注册、登录、注销不要求此头。

同一用户同一键重复发送相同操作时，返回第一次成功的响应体，头 `Idempotency-Replayed: true`；同键换参数、资源或操作返回 409 `IDEMPOTENCY_KEY_REUSED`。第一次失败不会占用该键。网络超时重试应保留该键；新的操作生成新键。重放的是原始响应快照，需要最新任务状态时再 GET。

所有时间均为 ISO 8601，必须包含时区，如 `2030-01-01T12:00:00+08:00`。服务端用 UTC 比较，时间片按 UTC+8。报酬、累计金额、数量使用 JSON 整数；`20.5`、`"20"`、`true` 均不能作为报酬。

## 接口清单

下表路径省略 `/api/v1`。写请求带 `Authorization` 和 `Idempotency-Key`。

| 方法与路径 | 用途 | 请求主体或参数 |
| --- | --- | --- |
| POST /auth/register | 注册普通学生 | student_id、name、password（8–128 位）、contact（1–128 字符） |
| POST /auth/login | 登录 | username、password、role（student 默认，或 admin） |
| POST /auth/logout | 注销当前令牌 | 无 |
| GET /me | 当前身份信息 | 无 |
| GET /me/earnings | 本人已完成接单的累计报酬 | 无 |
| GET /me/credit-ledger | 本人信誉流水及来源 | offset、limit |
| GET /locations | 地点搜索 | 可选 q，支持名称与别名 |
| GET /map/task-counts | 地图地点和待接任务数 | 无 |
| GET /tasks | 任务大厅 | status 默认 OPEN，pickup_location_id、delivery_location_id、q、sort、offset、limit |
| GET /me/tasks | 我发布的所有状态任务 | offset、limit |
| POST /tasks | 发布委托 | 见下方示例 |
| GET /tasks/{id} | 任务详情与物品包 | 无 |
| POST /tasks/{id}/accept | 抢单 | 无主体；返回 acceptance_id |
| POST /tasks/{id}/cancel | 取消整张委托 | reason |
| POST /tasks/{id}/reward | 提高报酬 | reward，新的总报酬，必须高于当前值 |
| GET /tasks/{id}/acceptances | 接单历史 | offset、limit；发布者/管理员看全部，接单者只看自己的 |
| GET /me/acceptances | 我接过的任务记录 | offset、limit |
| GET /acceptances/{id} | 接单详情、接单人资料、凭证与评价 | 仅相关双方/管理员 |
| POST /acceptances/{id}/pickup | 接单者确认领取 | 无主体 |
| POST /acceptances/{id}/deliver | 接单者确认送达 | 无主体，须先上传 DELIVERY 凭证 |
| POST /acceptances/{id}/confirm | 委托人确认收货并完成订单 | 无主体 |
| POST /acceptances/{id}/withdraw | 接单者领取前退出 | reason |
| POST /acceptances/{id}/release | 发布者撤销本次接单并重新开放委托 | reason，仅未领取、未过期的有效接单 |
| GET /acceptances/{id}/contact | 查看申请状态及已获同意的联系方式 | 仅本次接单双方 |
| POST /acceptances/{id}/contact-requests | 向本次接单的对方申请联系方式 | 无主体 |
| POST /acceptances/{id}/contact-requests/respond | 答复本人收到的申请 | decision 为 APPROVE 或 REJECT |
| POST /acceptances/{id}/review | 委托人评价 | rating：GOOD / NEUTRAL / BAD；content 可选 |
| POST /items/{id}/images | 上传物品图片 | multipart 文件字段 file，查询参数 caption 可选 |
| POST /acceptances/{id}/images | 上传履约凭证 | multipart 文件字段 file，必填查询参数 stage=PICKUP 或 DELIVERY，caption 可选 |
| GET /images/{id}/content | 读取图片二进制 | 需要令牌，履约凭证仅当事人/管理员 |
| POST /appeals | 提出申诉 | task_id、reason，evidence 可选 |
| GET /appeals | 我的申诉；管理员看全部 | status、task_id 可选，offset、limit |
| GET /appeals/{id} | 申诉详情和订单摘要 | 本人或管理员 |
| POST /admin/appeals/{id}/review | 审核 | decision=APPROVE/REJECT、resolution |
| POST /admin/tasks/expire | 手动补跑超时任务清理 | 无主体 |

`sort=reward_desc`（默认）或 `newest`。任务大厅默认只展示未过期的 OPEN 任务。其他状态传入对应枚举；个人发布任务使用 `/me/tasks`。地图响应每个地点包含 longitude、latitude、aliases、open_task_count。

## 发布示例

```json
{
  "title": "帮忙代领两个包裹",
  "description": "送到楼下即可",
  "reward": 20,
  "pickup_location_id": 1,
  "pickup_detail": "取件柜 A01",
  "delivery_location_id": 2,
  "delivery_detail": "宿舍楼下",
  "available_from": "2030-01-01T12:00:00+08:00",
  "deadline": "2030-01-01T14:00:00+08:00",
  "package_name": "包裹组",
  "items": [
    {"name":"包裹","category":"快递","quantity":2,"precautions":"易碎"}
  ],
  "pickup_windows": []
}
```

示例日期需换成未来时间，不能发布过去的领取时间。若立即可取，可以省略 available_from 或传 null，后端使用实际发布时间，避免前端时钟和网络延迟造成误差。发布后返回任务对象，包括 `task_id`、`status`、`is_overdue`、`active_acceptance_id`、`package.items` 和 `pickup_windows`。图片在创建任务取得 item_id 后单独上传。物品支持 description、precautions、location_detail，字段均可选。

可选领取窗口格式：`[{"date":"2030-01-01","start_minute":720}]`，表示 UTC+8 当天 12:00–12:30；start_minute 是 0–1410 的 30 倍数，完整时间片必须在任务允许时间内，不能重复。返回窗口使用 `slot_id`（start_minute / 30 + 1），不是 start_minute。

## 流程及状态

主流程：`OPEN → ACCEPTED → PICKED_UP → CONFIRMING → COMPLETED`。

前端必须保存抢单返回的 `acceptance_id`；后续领取、上传凭证、送达、确认、评价都针对该次接单记录。退出后重新接单产生新 ID，旧记录保留。任务 ID 与接单 ID 不能混用。

- 发布委托时设置报酬金额，任务、物品和时间片在同一事务创建。
- 接单：禁止自己接自己的任务；可以在最早领取时间之前接单，但只能在允许时间内领取。
- 上传：领取后、送达确认前可上传 PICKUP 或 DELIVERY 凭证。DELIVERY 凭证至少一张才可确认送达。
- deliver：接单者确认送达，设置 acceptor_confirmed_at，进入 CONFIRMING。
- confirm：委托人确认收货，设置 publisher_confirmed_at，并结束订单。该单报酬计入接单人的累计金额，信誉分同步更新。
- 领取前退出：记录 AGENT_WITHDRAW、扣 5 分并重新开放；若已截止则按 TIMEOUT 终止。
- 发布者撤销本次接单：以 `PUBLISHER_RELEASE` 结束该接单，委托恢复为 `OPEN`，保留原报酬和双方信誉。之后接单产生新的接单 ID。
- 取消：待接任务可直接取消。未过期已接但未领取任务取消时，接单记录结束，委托人扣 5 分。
- 过期：服务启动时检查一次，此后每 30 秒检查。到期且尚未领取的 `OPEN`、`ACCEPTED` 任务自动结束为 `EXPIRED` 。已领取的任务标记 `is_overdue`，仍可送达和确认收货。
- 已领取后，取消、撤销本次接单和退出操作均返回 409。迟到送达仍可记录。

接单记录的终止类型是 COMPLETED、AGENT_WITHDRAW、PUBLISHER_CANCEL、PUBLISHER_RELEASE、TIMEOUT、ADMIN_TERMINATE；未终止时查询中的派生 status 为 ACTIVE。任务终态还包括 CANCELED、EXPIRED。评价仅支持 V3.0 单向好/中/差，完成加 2，评价分别加 1、0、减 3。

`GET /tasks`、`GET /me/tasks` 和 `GET /tasks/{task_id}` 返回任务的 `expiry_reason`。任务状态为 `EXPIRED` 时，按结束时的接单记录返回以下值：

| `expiry_reason` | 含义 |
| --- | --- |
| `UNACCEPTED` | 到期时无人有效接单，含此前撤回或撤销后无人重新接单的情况 |
| `ACCEPTED_NOT_PICKED_UP` | 到期时已有接单，但尚未确认取物 |
| `null` | 任务状态不是 `EXPIRED`，包括已领取且过截止时间的任务 |

## 接单人资料和联系方式

订单详情中的 `publisher_profile` 提供发布者姓名和信誉分。接单详情中的 `acceptor_profile` 包含 `name`、`credit_score`、`completed_count`，分别为姓名、当前信誉分和成功完成的接单数。联系方式保存在独立表内，注册、登录、个人资料和接单详情的返回值均无此字段。

新注册必须提交单行 `contact`，可填写手机号或常用社交账号。本次接单有效期间，发布者与接单人各自可以向对方申请。对方同意后，申请人才能看到对方的联系方式。两边方向独立，换人后需在新的接单记录上重新申请。

读取接口使用 `Cache-Control: private, no-store`，返回以下字段。接单结束后保留申请记录，关闭申请、答复和联系方式读取。其他账号返回 403。

| 字段 | 含义 |
| --- | --- |
| contact | 本人发出的申请获对方同意且本次接单仍有效时，返回对方联系方式。其余情况为 null |
| outgoing | 本人发出的申请 |
| incoming | 对方向本人发出的申请 |
| can_request | 本人目前可发起申请 |
| can_respond | 本人目前可处理收到的申请 |

申请状态为 `PENDING`、`APPROVED` 或 `REJECTED`。答复接口只处理本人收到的申请。同一次接单中，每个方向最多一笔申请。

订单的 `pickup_detail`、`delivery_detail` 和物品的 `location_detail` 只向发布者、当前有效接单人和管理员返回。其他浏览者仍可见取送地点名称，详细字段返回空值。

## 累计接单金额与订单申诉

`GET /me/earnings` 示例响应为 `{"data":{"total_earned":20}}`。`GET /me` 同时提供 `total_earned` 和 `credit_score`。累计接单金额由成功完成的订单报酬相加，发布、接受、取物、取消、过期、评价和申诉均不改变该统计。确认完成后，报酬不可修改，重复确认只统计一次。

发布者或接过该订单的人可通过 `POST /appeals` 提交 `{"task_id":12,"reason":"交接问题","evidence":"补充说明"}`。`evidence` 可选。每位用户同一订单最多一笔待审申诉，可用 `GET /appeals?task_id=12` 查询。详情返回关联订单摘要。管理员审核传 `{"decision":"APPROVE","resolution":"已核实"}` 或 `REJECT`。处理结果只记录状态和说明。信誉分供订单参与者参考，与发单、接单资格无关。

## 常见错误码

| code | 前端处理建议 |
| --- | --- |
| UNAUTHENTICATED / INVALID_CREDENTIALS | 重新登录 / 提示账号密码错误 |
| FORBIDDEN / SELF_ACCEPT_FORBIDDEN | 提示无权限 |
| TASK_UNAVAILABLE | 刷新大厅，提示任务已被接走或失效 |
| IDEMPOTENCY_KEY_REUSED | 检查前端是否错误复用了其他操作的键 |
| INVALID_TASK_STATE | 刷新任务详情，按最新状态显示操作 |
| CONTACT_UNAVAILABLE | 对方尚未填写联系方式 |
| CONTACT_REQUEST_RESOLVED | 申请已经处理，刷新状态 |
| DELIVERY_EVIDENCE_REQUIRED | 引导上传送达凭证 |
| OUTSIDE_PICKUP_TIME / OUTSIDE_PICKUP_WINDOW | 提示允许领取时间 |
| MANUAL_HANDLING_REQUIRED | 提示规则尚待人工处理 |
| REVIEW_EXISTS / APPEAL_EXISTS | 提示已有记录并刷新 |
| VALIDATION_ERROR | 按 details 中的字段提示参数错误 |

内存和 MySQL 模式使用同一套接口。`GET /health` 的 `storage` 和 `persistent` 表示当前模式。MySQL 模式保留历史数据和写入结果，在历史任务均过截止时间时，大厅默认返回空列表，可通过 `status=COMPLETED` 浏览历史任务。
