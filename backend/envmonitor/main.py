from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

WEB_BUILD = Path(__file__).resolve().parents[2] / "frontend" / "dist"
api = APIRouter(prefix="/api/v1", tags=["服务"])


class Health(BaseModel):
    status: str = "ok"


class ServiceInfo(BaseModel):
    name: str = "EnvMonitor"
    mode: str = "demo"


@api.get("/health")
def health() -> Health:
    return Health()


@api.get("/info")
def service_info() -> ServiceInfo:
    return ServiceInfo()


def create_app(web_build: Path = WEB_BUILD) -> FastAPI:
    app = FastAPI(title="EnvMonitor API")
    app.include_router(api)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "请求参数无效"}, status_code=422)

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


app = create_app()
