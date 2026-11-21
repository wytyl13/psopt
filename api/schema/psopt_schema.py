# api/schema/psopt_schema.py
"""psopt 请求体模型；默认值不在此重复，统一由算法入口 src.run.run_optimization 填。"""

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class PsoptParams(BaseModel):
    """求解参数，全部可选。"""
    horizon: Optional[int] = Field(None, description="求解时域（小时），默认 8760")
    window_size: Optional[int] = Field(None, description="滚动窗口长度，默认 336（仅 mode=annual）")
    step_size: Optional[int] = Field(None, description="滚动步长，默认 168（仅 mode=annual）")
    mip_gap: Optional[float] = Field(None, description="MILP 相对容差，默认 0.05（仅 mode=annual）")
    solver: Optional[str] = Field(None, description="求解器 gurobi/copt/cplex/highs，默认 gurobi")
    mode: Optional[str] = Field(None, description="求解模式 annual/trunc，默认 annual")
    trunc_win: Optional[int] = Field(None, description="trunc 每窗整数决策小时数，默认 72（仅 mode=trunc）")
    trunc_step: Optional[int] = Field(None, description="trunc 每次确定的前段小时数，默认 48（仅 mode=trunc）")
    trunc_lookahead: Optional[int] = Field(None, description="trunc 前瞻窗口小时数，默认 72（仅 mode=trunc）")
    trunc_back: Optional[int] = Field(None, description="trunc 回看窗口小时数，默认 24（仅 mode=trunc）")
    trunc_gap: Optional[float] = Field(None, description="trunc 窗口子模型 MIPGap，默认 0.015（仅 mode=trunc）")
    trunc_repair: Optional[int] = Field(None, description="trunc 切负荷局部修复半径（小时），默认 12（仅 mode=trunc）")


class PsoptTaskCreateReq(BaseModel):
    """创建求解任务请求。"""
    data: Dict[str, Any] = Field(..., description="后端全量数据（psopt JSON 解析结果）")
    params: PsoptParams = Field(default_factory=PsoptParams, description="求解参数，可省略")


class PsoptTaskIdReq(BaseModel):
    """按 task_id 查询请求。"""
    task_id: str = Field(..., description="任务 id")
