# api/routers/psopt_router.py
"""psopt 求解任务路由：创建 / 状态 / 结果。"""

import logging

from fastapi import APIRouter, Depends

from api.dependencies import get_task_manager
from api.response import make_response
from api.schema.psopt_schema import PsoptTaskCreateReq, PsoptTaskIdReq
from api.tasks import TaskManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/psopt", tags=["Psopt"])


@router.post("/task/create")
async def create_task(req: PsoptTaskCreateReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【创建求解任务】提交多省输入文件路径与求解参数，立即返回 task_id，后台串行求解（消纳、保供两种模式各算一遍），
    结果各写到输入文件旁。"""
    logger.info("[psopt] 创建任务: %s", req.model_dump())
    params = req.params.model_dump(exclude_unset=True, exclude_none=True)
    task_id = tm.submit(req.path, params, req.huji_flag)
    return make_response(True, "任务已提交", {"task_id": task_id})


@router.post("/task/status")
async def task_status(req: PsoptTaskIdReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【查询任务状态】返回状态与进度，不含结果数据。"""
    task = tm.get(req.task_id)
    if task is None:
        logger.warning("[psopt] 任务状态 %s: 任务不存在", req.task_id)
        raise ValueError(f"任务 {req.task_id} 不存在")
    body = {k: task[k] for k in ("status", "progress", "detailed_status", "error_message")}
    logger.info("[psopt] 任务状态 %s: %s", req.task_id, body)
    return make_response(True, "ok", body)


@router.get("/task/list")
async def task_list(tm: TaskManager = Depends(get_task_manager)):
    """【任务列表】全部任务的状态概览，按创建顺序，不含结果。"""
    return make_response(True, "ok", tm.list_all())


@router.post("/task/result")
async def task_result(req: PsoptTaskIdReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【取任务结果】返回 {"消纳": 结果文件路径, "保供": 结果文件路径}（内容见 API.md result 节）；仅 SUCCESS 状态可取。"""
    task = tm.get(req.task_id)
    if task is None:
        logger.warning("[psopt] 任务结果 %s: 任务不存在", req.task_id)
        raise ValueError(f"任务 {req.task_id} 不存在")
    if task["status"] != "SUCCESS":
        logger.warning("[psopt] 任务结果 %s: 未完成，当前状态 %s，原因 %s", req.task_id, task["status"], task["error_message"])
        raise ValueError(f"任务 {req.task_id} 未完成，当前状态 {task['status']}")
    logger.info("[psopt] 任务结果 %s: %s", req.task_id, task["result"])
    return make_response(True, "ok", task["result"])
