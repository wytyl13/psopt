#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/09 11:18
@Author  : weiyutao
@File    : run.py

psopt 算法包唯一入口（服务层与脚本共用）。
数据 dict 进（JSON 已解析），电力平衡表 dict 出；全流程：
水电月度展开 → 时序截断 → 校验 → 建模 → 五阶段滚动求解 → 结果提取 → 平衡表组装。
"""

import logging
from typing import Any, Dict, Optional

from src.data.loader import expand_monthly_hydro
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.solver.copt_adapter import CoptAdapter
from src.models import (
    build_objective,
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated, build_storage,
    build_load_and_dr, build_network, build_system_constraints,
)
from src.simulation.strategy import FiveStageStrategy
from src.solution.extractor import SolutionExtractor
from src.solution.reporter import Reporter

logger = logging.getLogger(__name__)


def _truncate(obj, full: int, n: int):
    """长度等于全年的时序截到 n，其余结构递归（同 check_one 做法）。

    Args:
        obj: 任意结构的数据（dict / list / 标量）。
        full (int): 全年长度（8760），仅该长度的 list 被截断。
        n (int): 截取后的时域长度。

    Returns:
        截断后的同结构数据。
    """
    if isinstance(obj, dict):
        return {k: _truncate(v, full, n) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:n] if len(obj) == full else [_truncate(v, full, n) for v in obj]
    return obj


def run_optimization(raw: Dict[str, Any], horizon: int = 8760, window_size: int = 336,
                     step_size: int = 168, mip_gap: float = 0.05, solver: str = "gurobi",
                     log_file: Optional[str] = None) -> Dict[str, Any]:
    """全流程求解：数据规范化 → 校验 → 建模 → 五阶段求解 → 电力平衡表。

    Args:
        raw (dict): 后端全量数据（JSON 解析结果；水电月度曲线在本函数内展开）。
        horizon (int): 求解时域（小时），默认 8760；小于全年时时序截断，
            供暖日历保持全年长度（检修开工可行集按全年算）。
        window_size (int): 滚动窗口长度，默认 336。
        step_size (int): 滚动步长，默认 168。
        mip_gap (float): MILP 相对容差，默认 0.05。
        solver (str): 求解器 'gurobi' / 'copt'，默认 gurobi。
        log_file (str): 求解日志文件路径；None 关闭日志。

    Returns:
        dict: 平衡表 {"headers": 列名列表, "rows": 行数组列表}。
    """
    expand_monthly_hydro(raw)
    is_heating = raw["system"]["timeseries"]["is_heating_t"]  # 年度供暖日历，不随 horizon 截
    full = raw["system"]["periods"]
    if horizon < full:
        raw = _truncate(raw, full, horizon)
        raw["system"]["timeseries"]["is_heating_t"] = is_heating
    raw["system"]["periods"] = horizon
    DataValidator(raw).validate()

    # 日志只写 log_file 不进终端（COPT 例外：Logging 同控终端与文件，无法只关终端）
    adapter_cls = GurobiAdapter if solver == "gurobi" else CoptAdapter
    model = Model(solver=adapter_cls(mip_gap=mip_gap, log_file=log_file, console_log=False))
    costs = []
    for zone in raw["zones"]:
        for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
                   build_renewable, build_csp, build_re_integrated, build_storage,
                   build_load_and_dr):
            costs.append(fn(model, zone, raw))
        costs.append(build_network(model, zone, raw, raw))  # 返回省间互济惩罚成本（空通道 0.0）
    build_system_constraints(model, raw, raw)
    build_objective(model, costs)

    n_bin = sum(len(model.get_var(n)) for n in model.get_binary_var_names())
    logger.info("模型规模（%dh）：变量 %d（二进制 %d），约束 %d",
                horizon, model.num_vars, n_bin, model.num_constrs)

    FiveStageStrategy(model, total_periods=horizon, window_size=window_size,
                      step_size=step_size).run()

    sol = SolutionExtractor(model).extract_all()
    return Reporter(sol, raw).build_balance_table()