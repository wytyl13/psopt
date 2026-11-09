# api/schema/psopt_schema.py
"""psopt 请求体模型；默认值不在此重复，统一由算法入口 src.run.run_optimization 填。"""

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class PsoptParams(BaseModel):
    """求解参数，全部可选。"""
    horizon: Optional[int] = Field(None, description="求解时域（小时），默认 8760")
    window_size: Optional[int] = Field(None, description="滚动窗口长度，默认 336")
    step_size: Optional[int] = Field(None, description="滚动步长，默认 168")
    mip_gap: Optional[float] = Field(None, description="MILP 相对容差，默认 0.05")
    solver: Optional[str] = Field(None, description="求解器 gurobi/copt，默认 gurobi")


class PsoptTaskCreateReq(BaseModel):
    """创建求解任务请求。"""
    data: Dict[str, Any] = Field(..., description="后端全量数据（psopt JSON 解析结果）")
    params: PsoptParams = Field(default_factory=PsoptParams, description="求解参数，可省略")


class PsoptTaskIdReq(BaseModel):
    """按 task_id 查询请求。"""
    task_id: str = Field(..., description="任务 id")
