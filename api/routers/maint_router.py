# api/routers/maint_router.py
"""检修前置模型路由：同步规划。"""

from fastapi import APIRouter, Depends

from api.dependencies import get_task_manager
from api.response import make_response
from api.schema.maint_schema import MaintPlanReq
from api.tasks import TaskManager
from src.run import run_maintenance_plan

router = APIRouter(prefix="/api/maintenance", tags=["Maintenance"])


@router.post("/plan")
def plan(req: MaintPlanReq, tm: TaskManager = Depends(get_task_manager)):
    """【年度检修规划】同步返回各机组检修等级与天数。

    模型小、秒级出解，不走任务表；数据校验错在本响应即 400（message 指明位置）。
    同步 def 路由跑在线程池，锁等待不阻塞事件循环。
    """
    params = req.params.model_dump(exclude_unset=True, exclude_none=True)
    with tm.solve_lock:  # 与后台求解任务共用串行锁（license 一次一个求解）
        result = run_maintenance_plan(req.data, **params)
    return make_response(True, "ok", result)
