# api/server/psopt_server.py
"""FastAPI app 装配：lifespan、跨域、请求日志中间件、健康检查、全局异常。"""

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from api.response import make_response
from api.routers.psopt_router import router as psopt_router
from api.routers.maint_router import router as maint_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """无重资源启停（求解器随任务内创建）。"""
    yield


app = FastAPI(title="psopt 优化服务", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"],
)
app.include_router(psopt_router)
app.include_router(maint_router)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """请求日志：方法、路径、耗时。"""
    start = time.time()
    response = await call_next(request)
    logger.info("%s %s %.0fms", request.method, request.url.path,
                (time.time() - start) * 1000)
    return response


@app.get("/api/health")
async def health():
    """【健康检查】"""
    return make_response(True, "ok", {"status": "UP"})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """请求体校验失败 → 400，指明字段。"""
    detail = "; ".join(".".join(str(x) for x in e["loc"]) + ": " + e["msg"]
                       for e in exc.errors())
    return make_response(False, f"请求参数错误: {detail}", None, status_code=400)


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    """参数/数据错误 → 400。"""
    return make_response(False, str(exc), None, status_code=400)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """未捕获异常 → 500；堆栈只进日志不进 message。"""
    logger.error("未处理异常 %s %s: %s", request.method, request.url.path,
                 exc, exc_info=True)
    return make_response(False, f"Internal Server Error: {exc}", None,
                         status_code=500)
