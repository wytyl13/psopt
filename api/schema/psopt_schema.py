# api/schema/psopt_schema.py
"""psopt 请求体模型；默认值不在此重复，统一由算法入口 src.run.run_optimization 填。"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class PsoptParams(BaseModel):
    """求解参数，全部可选。"""
    horizon: Optional[int] = Field(None, description="求解时域（小时），默认 8760")
    window_size: Optional[int] = Field(None, description="滚动窗口长度，默认 336（仅 mode=annual）")
    step_size: Optional[int] = Field(None, description="滚动步长，默认 168（仅 mode=annual）")
    mip_gap: Optional[float] = Field(None, description="MILP 相对容差，默认 0.05（仅 mode=annual）")
    solver: Optional[str] = Field(None, description="求解器 gurobi/copt/cplex/highs，默认 gurobi")
    mode: Optional[str] = Field(None, description="求解模式 trunc/annual，默认 trunc")
    trunc_win: Optional[int] = Field(None, description="trunc 每窗整数决策小时数，默认 72（仅 mode=trunc）")
    trunc_step: Optional[int] = Field(None, description="trunc 每次确定的前段小时数，默认 48（仅 mode=trunc）")
    trunc_lookahead: Optional[int] = Field(None, description="trunc 前瞻窗口小时数，默认 72（仅 mode=trunc）")
    trunc_back: Optional[int] = Field(None, description="trunc 回看窗口小时数，默认 24（仅 mode=trunc）")
    trunc_gap: Optional[float] = Field(None, description="trunc 窗口子模型 MIPGap，默认 0.015（仅 mode=trunc）")
    trunc_repair: Optional[int] = Field(None, description="trunc 切负荷局部修复半径（小时），默认 12（仅 mode=trunc）")


class PsoptTaskCreateReq(BaseModel):
    """创建求解任务请求：path 指向服务器上的多省输入文件，后台把消纳、保供两种模式各算一遍；huji_flag 只用于通道端点检查，
    channels、chain_overrides 两项同 scps 请求体，收下不读。"""
    path: str = Field(..., description="多省输入文件在服务器上的路径（.json / .jsonc），内容是数组 [{省}, …]")
    huji_flag: bool = Field(False, description="可选，默认 false。省间互济通道的一端不在 zones 里时：false 不报错、这条通道不建模，"
                                               "true 报错（psopt 不做省间互济）")
    channels: List[Dict[str, Any]] = Field(default_factory=list, description="省间互济通道（psopt 不读）")
    chain_overrides: Optional[Dict[str, List[Dict[str, Any]]]] = Field(None, description="第一阶段执行链表 {省名: [行…]}（psopt 不读）")
    params: PsoptParams = Field(default_factory=PsoptParams, description="求解参数，可省略")


class PsoptTaskIdReq(BaseModel):
    """按 task_id 查询请求。"""
    task_id: str = Field(..., description="任务 id")
