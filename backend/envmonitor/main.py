from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, projects, reference, samples, tasks
from .db import DatabaseSetupError, Profile, check_database, database_engine
from .local_runtime import record_event

WEB_BUILD = Path(__file__).resolve().parents[2] / "frontend" / "dist"
api = APIRouter(prefix="/api/v1", tags=["服务"])


class Health(BaseModel):
    status: str = "ok"


class ServiceInfo(BaseModel):
    name: str = "EnvMonitor"


@api.get("/health")
def health() -> Health:
    return Health()


@api.get("/health/database", responses={503: {"description": "数据库不可用"}})
def database_health(request: Request) -> Health:
    engine = request.app.state.engine
    if engine is None:
        raise DatabaseSetupError("尚未配置数据库连接，请运行 ConfigureDb。")
    check_database(engine, request.app.state.profile, require_migration=True)
    return Health()


@api.get("/info")
def service_info() -> ServiceInfo:
    return ServiceInfo()


api.include_router(auth.router)
api.include_router(projects.router)
api.include_router(reference.router)
api.include_router(samples.router)
api.include_router(tasks.router)


def create_app(
    web_build: Path = WEB_BUILD, *, profile: Profile = "dev", engine: Engine | None = None
) -> FastAPI:
    owns_engine = engine is None
    if engine is None:
        try:
            engine = database_engine(profile)
        except DatabaseSetupError:
            pass
    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if owns_engine and engine is not None:
                engine.dispose()

    app = FastAPI(title="EnvMonitor API", lifespan=lifespan)
    app.state.profile = profile
    app.state.engine = engine
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.include_router(api)

    @app.middleware("http")
    async def prevent_api_caching(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception as exc:
            record_event(f"应用请求处理异常（{type(exc).__name__}）。")
            response = JSONResponse({"detail": "服务处理异常，请查看本机运行日志。"}, status_code=500)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        if any(error["type"] == "surface_target" for error in errors):
            return JSONResponse({"detail": "地表水目标须为Ⅰ至Ⅴ类、待确认或留空。"}, status_code=422)
        blank_name = any(error["loc"] == ("body", "name") and error["type"] == "string_too_short"
                         for error in errors)
        detail = "请求参数无效，请检查输入。"
        if blank_name:
            detail = "请输入项目名称。" if _request.url.path.startswith("/api/v1/projects") else "请输入名称。"
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(DatabaseSetupError)
    async def database_setup_error(_request: Request, exc: DatabaseSetupError) -> JSONResponse:
        record_event(f"数据库检查未通过：{exc}")
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=503)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        record_event(f"应用数据库操作失败（{type(exc).__name__}）。")
        detail = "数据库尚未迁移，请运行 Migrate。" if state == "42P01" else "数据库操作失败，请检查连接后重试。"
        return JSONResponse({"detail": detail}, status_code=503)

    index = web_build / "index.html"
    assets = web_build / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    @app.get("/{path:path}", include_in_schema=False)
    def web_page(path: str) -> FileResponse:
        if path.split("/", 1)[0] in {"api", "assets"}:
            raise HTTPException(status_code=404, detail="接口或资源不存在")
        if not index.is_file():
            raise HTTPException(status_code=404, detail="前端尚未构建")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
