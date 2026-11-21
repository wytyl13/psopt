# api/schema/maint_schema.py
"""检修规划请求体模型；默认值不在此重复，统一由算法入口 src.run.run_maintenance_plan 填。"""

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class MaintPlanParams(BaseModel):
    """求解参数，全部可选。"""
    solver: Optional[str] = Field(None, description="求解器 gurobi/copt/cplex/highs，默认 gurobi")


class MaintPlanReq(BaseModel):
    """检修规划请求。"""
    data: Dict[str, Any] = Field(..., description="检修规划输入（examples/maint_plan_input.json 结构）")
    params: MaintPlanParams = Field(default_factory=MaintPlanParams, description="求解参数，可省略")
