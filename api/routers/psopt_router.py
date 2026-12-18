# api/routers/psopt_router.py
"""psopt 求解任务路由：创建 / 状态 / 结果。"""

from fastapi import APIRouter, Depends

from api.dependencies import get_task_manager
from api.response import make_response
from api.schema.psopt_schema import PsoptTaskCreateReq, PsoptTaskIdReq
from api.tasks import TaskManager

router = APIRouter(prefix="/api/psopt", tags=["Psopt"])


@router.post("/task/create")
async def create_task(req: PsoptTaskCreateReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【创建求解任务】提交多省输入文件路径与求解参数，立即返回 task_id，后台串行求解，结果写到输入文件旁。"""
    params = req.params.model_dump(exclude_unset=True, exclude_none=True)
    task_id = tm.submit(req.path, params)
    return make_response(True, "任务已提交", {"task_id": task_id})


@router.post("/task/status")
async def task_status(req: PsoptTaskIdReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【查询任务状态】返回状态与进度，不含结果数据。"""
    task = tm.get(req.task_id)
    if task is None:
        raise ValueError(f"任务 {req.task_id} 不存在")
    body = {k: task[k] for k in ("status", "progress", "detailed_status", "error_message")}
    return make_response(True, "ok", body)


@router.get("/task/list")
async def task_list(tm: TaskManager = Depends(get_task_manager)):
    """【任务列表】全部任务的状态概览，按创建顺序，不含结果。"""
    return make_response(True, "ok", tm.list_all())


@router.post("/task/result")
async def task_result(req: PsoptTaskIdReq,
                      tm: TaskManager = Depends(get_task_manager)):
    """【取任务结果】返回 {"path": 结果文件路径}（内容见 API.md result 节）；仅 SUCCESS 状态可取。"""
    task = tm.get(req.task_id)
    if task is None:
        raise ValueError(f"任务 {req.task_id} 不存在")
    if task["status"] != "SUCCESS":
        raise ValueError(f"任务 {req.task_id} 未完成，当前状态 {task['status']}")
    return make_response(True, "ok", {"path": task["result"]})
