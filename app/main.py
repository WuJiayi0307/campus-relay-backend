from contextlib import asynccontextmanager
import logging
from typing import Annotated, Literal

from anyio import create_task_group, sleep, to_thread
from fastapi import Depends, FastAPI, File, Header, Path, Query, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .client_state import client_state
from .config import Settings
from .errors import BusinessError
from .schemas import (AppealCreate, AppealDecision, ContactDecision, ContactUpdate, CreditAdjustment, Login, Reason, Register,
                      ReviewCreate, RewardChange, SystemMessageCreate, TaskCreate)
from .security import Principal
from .service import CampusService, utcnow
from .storage import MemoryStore

logger = logging.getLogger("campus_backend")
TASK_EXPIRY_INTERVAL_SECONDS = 30
bearer = HTTPBearer(auto_error=False)
TaskStatus = Literal["OPEN", "ACCEPTED", "PICKED_UP", "CONFIRMING", "COMPLETED", "CANCELED", "EXPIRED"]


def service(request: Request) -> CampusService:
    return request.app.state.service


def current_actor(svc: Annotated[CampusService, Depends(service)],
                  credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise BusinessError("UNAUTHENTICATED", "请提供 Bearer 登录令牌", 401)
    return svc.authenticate(credentials.credentials)


Service = Annotated[CampusService, Depends(service)]
Actor = Annotated[Principal, Depends(current_actor)]
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
Idempotency = Annotated[str, Header(alias="Idempotency-Key", min_length=8,
                                    max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]
PageOffset = Annotated[int, Query(ge=0)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
Id = Annotated[int, Path(gt=0)]


def ok(data):
    return {"data": data}


def write(svc, actor, operation, payload, key, resource_id=None, status=200):
    data, replayed = svc.execute(actor, operation, payload, key, resource_id)
    return JSONResponse(status_code=status, content=jsonable_encoder(ok(data)),
                        headers={"Idempotency-Replayed": str(replayed).lower()})


def create_app(settings=None, store=None, clock=utcnow):
    settings = settings or Settings.from_env()
    if store is None:
        if settings.storage == "mysql":
            from .mysql_store import MySQLStore
            store = MySQLStore(settings)
        elif settings.storage == "memory":
            store = MemoryStore()
        else:
            raise ValueError("APP_STORAGE 必须是 memory 或 mysql")
    svc = CampusService(store, settings, clock)
    if store.backend == "memory":
        svc.initialize()

    async def sweep():
        try:
            await to_thread.run_sync(svc.expire_due_tasks)
        except Exception:
            logger.exception("自动结束过期任务失败")

    async def run_expiry():
        while True:
            await sleep(TASK_EXPIRY_INTERVAL_SECONDS)
            await sweep()

    @asynccontextmanager
    async def lifespan(_app):
        await sweep()
        async with create_task_group() as tasks:
            tasks.start_soon(run_expiry)
            try:
                yield
            finally:
                tasks.cancel_scope.cancel()

    version = "0.2.0"
    app = FastAPI(title="校园物品代领平台 API", version=version, lifespan=lifespan,
        description="适配 V3.1 MySQL 数据和内存演示模式。写接口需要 Idempotency-Key。")
    app.state.service = svc
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
        allow_credentials=False, allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["Idempotency-Replayed"])

    @app.exception_handler(BusinessError)
    async def business_error(request, exc):
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message}},
                            headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # 不回显密码、图片或整份请求体。
        details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"], "type": e["type"]}
                   for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {
            "code": "VALIDATION_ERROR", "message": "请求参数不合法", "details": details}})

    @app.exception_handler(Exception)
    async def unexpected_error(request, exc):
        logger.error("请求处理失败", exc_info=(type(exc), exc, exc.__traceback__))
        return JSONResponse(status_code=500, content={"error": {
            "code": "INTERNAL_ERROR", "message": "服务暂时无法完成请求，请稍后重试"}})

    @app.get("/health", tags=["运行状态"])
    def health():
        return ok({"status": "ok", "storage": store.backend,
                   "demo_mode": store.backend == "memory" and settings.demo_mode,
                   "persistent": store.backend == "mysql", "version": version})

    prefix = "/api/v1"

    @app.post(prefix + "/auth/register", tags=["账户"], status_code=201)
    def register(data: Register, svc: Service):
        """注册普通学生，必须填写联系方式。"""
        return ok(svc.register(data))

    @app.post(prefix + "/auth/login", tags=["账户"])
    def login(data: Login, svc: Service):
        return ok(svc.login(data))

    @app.post(prefix + "/auth/logout", tags=["账户"])
    def logout(svc: Service, actor: Actor,
               credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
        return ok(svc.logout(credentials.credentials))

    @app.get(prefix + "/me", tags=["账户"])
    def me(svc: Service, actor: Actor):
        return ok(svc.query(actor, "me"))

    @app.post(prefix + "/me/contact", tags=["账户"])
    def update_contact(data: ContactUpdate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "update_contact", data.model_dump(), key)

    @app.post(prefix + "/me/close", tags=["账户"])
    def close_account(svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "close_account", {}, key)

    @app.post(prefix + "/admin/credit-adjustments", tags=["管理"])
    def adjust_credit(data: CreditAdjustment, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "adjust_credit", data.model_dump(), key, status=201)

    @app.post(prefix + "/admin/system-messages", tags=["管理"], status_code=201)
    def publish_system_message(data: SystemMessageCreate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "broadcast_system_message", data.model_dump(), key, status=201)

    @app.post(prefix + "/me/notifications/read-all", tags=["账户"])
    def read_all_notifications(svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "read_notifications", {}, key)

    @app.post(prefix + "/me/notifications/{notification_id}/read", tags=["账户"])
    def read_notification(notification_id: Id, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "read_notifications", {}, key, notification_id)

    @app.get(prefix + "/me/earnings", tags=["账户"])
    def earnings(svc: Service, actor: Actor):
        """统计本人已完成接单的累计报酬。"""
        return ok(svc.query(actor, "earnings"))

    @app.get(prefix + "/me/credit-ledger", tags=["账户"])
    def credits(svc: Service, actor: Actor, offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "credit_ledger", offset=offset, limit=limit))

    @app.get(prefix + "/client-state", tags=["客户端"])
    def client_read(svc: Service, credentials: BearerCredentials, response: Response,
                    task_id: Annotated[int | None, Query(gt=0)] = None):
        actor = svc.authenticate(credentials.credentials) if credentials else None
        response.headers["Cache-Control"] = "private, no-store"
        return ok(client_state(svc, actor, task_id))

    @app.get(prefix + "/locations", tags=["地点与地图"])
    def locations(svc: Service, actor: Actor, q: Annotated[str | None, Query(max_length=100)] = None):
        return ok(svc.query(actor, "locations", q=q))

    @app.get(prefix + "/map/task-counts", tags=["地点与地图"])
    def map_counts(svc: Service, actor: Actor):
        return ok(svc.query(actor, "map"))

    @app.get(prefix + "/tasks", tags=["任务"])
    def tasks(svc: Service, actor: Actor, status: TaskStatus | None = "OPEN",
              campus: Literal["zhongguancun", "tongzhou"] | None = None,
              pickup_location_id: Annotated[int | None, Query(gt=0)] = None,
              delivery_location_id: Annotated[int | None, Query(gt=0)] = None,
              q: Annotated[str | None, Query(max_length=150)] = None,
              sort: Literal["reward_desc", "newest"] = "reward_desc",
              offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "tasks", status=status, campus=campus, pickup_location_id=pickup_location_id,
            delivery_location_id=delivery_location_id, q=q, sort=sort, offset=offset, limit=limit))

    @app.get(prefix + "/me/tasks", tags=["任务"])
    def my_tasks(svc: Service, actor: Actor, offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "my_tasks", offset=offset, limit=limit))

    @app.post(prefix + "/tasks", tags=["任务"], status_code=201)
    def publish(data: TaskCreate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "publish", data.model_dump(), key, status=201)

    @app.post(prefix + "/tasks/{task_id}/edit", tags=["任务"])
    def edit_task(task_id: Id, data: TaskCreate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "edit_task", data.model_dump(exclude_unset=True), key, task_id)

    @app.get(prefix + "/tasks/{task_id}", tags=["任务"])
    def task(task_id: Id, svc: Service, actor: Actor):
        return ok(svc.query(actor, "task", id=task_id))

    @app.post(prefix + "/tasks/{task_id}/accept", tags=["任务"] , status_code=201)
    def accept(task_id: Id, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "accept", {}, key, task_id, 201)

    @app.post(prefix + "/tasks/{task_id}/cancel", tags=["任务"])
    def cancel(task_id: Id, data: Reason, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "cancel", data.model_dump(), key, task_id)

    @app.post(prefix + "/tasks/{task_id}/reward", tags=["任务"])
    def reward(task_id: Id, data: RewardChange, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "reward", data.model_dump(), key, task_id)

    @app.get(prefix + "/tasks/{task_id}/acceptances", tags=["接单"])
    def task_acceptances(task_id: Id, svc: Service, actor: Actor, offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "task_acceptances", id=task_id, offset=offset, limit=limit))

    @app.get(prefix + "/me/acceptances", tags=["接单"])
    def my_acceptances(svc: Service, actor: Actor, offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "my_acceptances", offset=offset, limit=limit))

    @app.get(prefix + "/acceptances/{acceptance_id}", tags=["接单"])
    def acceptance(acceptance_id: Id, svc: Service, actor: Actor):
        return ok(svc.query(actor, "acceptance", id=acceptance_id))

    @app.post(prefix + "/acceptances/{acceptance_id}/pickup", tags=["接单"])
    def pickup(acceptance_id: Id, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "pickup", {}, key, acceptance_id)

    @app.post(prefix + "/acceptances/{acceptance_id}/deliver", tags=["接单"])
    def deliver(acceptance_id: Id, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "deliver", {}, key, acceptance_id)

    @app.post(prefix + "/acceptances/{acceptance_id}/confirm", tags=["接单"])
    def confirm(acceptance_id: Id, svc: Service, actor: Actor, key: Idempotency):
        """委托人确认收货，完成订单并计入接单人的累计金额。"""
        return write(svc, actor, "confirm", {}, key, acceptance_id)

    @app.post(prefix + "/acceptances/{acceptance_id}/withdraw", tags=["接单"])
    def withdraw(acceptance_id: Id, data: Reason, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "withdraw", data.model_dump(), key, acceptance_id)

    @app.post(prefix + "/acceptances/{acceptance_id}/release", tags=["接单"])
    def release(acceptance_id: Id, data: Reason, svc: Service, actor: Actor, key: Idempotency):
        """发布者撤销未领取的本次接单，重新开放委托。"""
        return write(svc, actor, "release", data.model_dump(), key, acceptance_id)

    @app.get(prefix + "/acceptances/{acceptance_id}/contact", tags=["联系方式"])
    def acceptance_contact(acceptance_id: Id, svc: Service, actor: Actor, response: Response):
        """查看本次接单的申请状态，以及已获对方同意的联系方式。"""
        response.headers["Cache-Control"] = "private, no-store"
        return ok(svc.query(actor, "acceptance_contact", id=acceptance_id))

    @app.post(prefix + "/acceptances/{acceptance_id}/contact-requests", tags=["联系方式"], status_code=201)
    def request_contact(acceptance_id: Id, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "request_contact", {}, key, acceptance_id, 201)

    @app.post(prefix + "/acceptances/{acceptance_id}/contact-requests/respond", tags=["联系方式"])
    def respond_to_contact(acceptance_id: Id, data: ContactDecision, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "respond_to_contact", data.model_dump(), key, acceptance_id)

    @app.post(prefix + "/acceptances/{acceptance_id}/review", tags=["评价与申诉"], status_code=201)
    def review(acceptance_id: Id, data: ReviewCreate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "review", data.model_dump(), key, acceptance_id, 201)

    @app.post(prefix + "/items/{item_id}/images", tags=["图片"], status_code=201)
    async def item_image(item_id: Id, svc: Service, actor: Actor, key: Idempotency,
                         file: Annotated[UploadFile, File()],
                         caption: Annotated[str | None, Query(max_length=2000)] = None):
        content = await file.read(5 * 1024 * 1024 + 1)
        await file.close()
        return write(svc, actor, "image", {"item_id": item_id, "acceptance_id": None,
            "evidence_stage": None, "content": content, "caption": caption}, key, status=201)

    @app.post(prefix + "/acceptances/{acceptance_id}/images", tags=["图片"], status_code=201)
    async def evidence(acceptance_id: Id, svc: Service, actor: Actor, key: Idempotency,
                       stage: Literal["PICKUP", "DELIVERY"], file: Annotated[UploadFile, File()],
                       caption: Annotated[str | None, Query(max_length=2000)] = None,
                       confirm_pickup: bool = False):
        content = await file.read(5 * 1024 * 1024 + 1)
        await file.close()
        if confirm_pickup and stage != "PICKUP":
            raise BusinessError("INVALID_EVIDENCE_STAGE", "确认取物时必须提交取物凭证", 422)
        operation = "pickup_evidence" if confirm_pickup else "image"
        return write(svc, actor, operation, {"item_id": None, "acceptance_id": acceptance_id,
            "evidence_stage": stage, "content": content, "caption": caption}, key, acceptance_id if confirm_pickup else None, status=201)

    @app.get(prefix + "/images/{image_id}/content", tags=["图片"])
    def image_content(image_id: Id, svc: Service, actor: Actor):
        content, mime = svc.image_content(actor, image_id)
        return Response(content, media_type=mime, headers={"X-Content-Type-Options": "nosniff",
                        "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.post(prefix + "/appeals", tags=["评价与申诉"], status_code=201)
    def appeal(data: AppealCreate, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "appeal", data.model_dump(), key, status=201)

    @app.get(prefix + "/appeals", tags=["评价与申诉"])
    def appeals(svc: Service, actor: Actor,
                status: Literal["PENDING", "REJECTED", "APPROVED"] | None = None,
                task_id: Annotated[int | None, Query(gt=0)] = None,
                offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "appeals", status=status, task_id=task_id, offset=offset, limit=limit))

    @app.get(prefix + "/appeals/{appeal_id}", tags=["评价与申诉"])
    def appeal_detail(appeal_id: Id, svc: Service, actor: Actor):
        return ok(svc.query(actor, "appeal", id=appeal_id))

    @app.post(prefix + "/admin/appeals/{appeal_id}/review", tags=["管理"])
    def decide(appeal_id: Id, data: AppealDecision, svc: Service, actor: Actor, key: Idempotency):
        return write(svc, actor, "decide", data.model_dump(), key, appeal_id)

    @app.get(prefix + "/admin/appeals", tags=["管理"])
    def admin_appeals(svc: Service, actor: Actor,
                      status: Literal["PENDING", "REJECTED", "APPROVED"] | None = None,
                      task_id: Annotated[int | None, Query(gt=0)] = None,
                      offset: PageOffset = 0, limit: PageLimit = 20):
        return ok(svc.query(actor, "admin_appeals", status=status, task_id=task_id, offset=offset, limit=limit))

    return app
