#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/09 11:18
@Author  : weiyutao
@File    : run.py

psopt 算法包唯一入口（服务层与脚本共用）。
两个入口：run_optimization 主调度模型（数据 dict 进，{balance 平衡表, overhaul 检修计划} dict 出；
全流程：水电月度展开 → 时序截断 → 校验 → 建模 → 五阶段滚动求解 → 结果提取 → 平衡表组装）；
run_maintenance_plan 检修前置模型（检修规划输入 dict 进，规划结果 dict 出）。
"""

import logging
from typing import Any, Dict, Optional

from src.data.loader import expand_monthly_hydro
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.solver.copt_adapter import CoptAdapter
from src.solver.cplex_adapter import CplexAdapter
from src.solver.highs_adapter import HighsAdapter

# 求解器名 → 适配器（两入口共用；非法名在此统一报错，不再静默落到 COPT）
_ADAPTERS = {"gurobi": GurobiAdapter, "copt": CoptAdapter, "cplex": CplexAdapter,
              "highs": HighsAdapter}
from src.models import (
    build_objective,
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated, build_storage,
    build_load_and_dr, build_network, build_system_constraints,
    solve_maintenance_plan,
)
from src.simulation.strategy import FiveStageStrategy
from src.simulation.trunc_strategy import TruncWindowStrategy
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
                     log_file: Optional[str] = None, mode: str = "annual",
                     trunc_win: int = 72, trunc_step: int = 48, trunc_lookahead: int = 72,
                     trunc_back: int = 24, trunc_gap: float = 0.015,
                     trunc_repair: int = 12) -> Dict[str, Any]:
    """全流程求解：数据规范化 → 校验 → 建模 → 求解 → 电力平衡表。

    Args:
        raw (dict): 后端全量数据（JSON 解析结果；水电月度曲线在本函数内展开）。
        horizon (int): 求解时域（小时），默认 8760；小于全年时时序截断，
            供暖日历保持全年长度（检修开工可行集按全年算）。
        window_size (int): 滚动窗口长度，默认 336（仅 mode='annual'）。
        step_size (int): 滚动步长，默认 168（仅 mode='annual'）。
        mip_gap (float): MILP 相对容差，默认 0.05（仅 mode='annual'）。
        solver (str): 求解器 'gurobi' / 'copt' / 'cplex' / 'highs'，默认 gurobi。
        log_file (str): 求解日志文件路径；None 关闭日志。
        mode (str): 求解模式，默认 'annual'（每窗解全年模型的五阶段策略）；
            'trunc' 为截断窗口求解模式 B（MATLAB trunc 口径，全年 8760h 用）。
        trunc_win (int): trunc 模式每窗整数决策小时数，默认 72（仅 mode='trunc'）。
        trunc_step (int): trunc 模式每次确定的前段小时数，默认 48（仅 mode='trunc'）。
        trunc_lookahead (int): trunc 模式前瞻窗口小时数，默认 72（仅 mode='trunc'）。
        trunc_back (int): trunc 模式回看窗口小时数，默认 24（仅 mode='trunc'）。
        trunc_gap (float): trunc 模式窗口子模型 MIPGap，默认 0.015（仅 mode='trunc'）。
        trunc_repair (int): trunc 模式切负荷局部修复半径（小时），默认 12（仅 mode='trunc'）。

    Returns:
        dict: {"balance": 平衡表 {"headers": 列名列表, "rows": 行数组列表},
            "overhaul": 煤电检修计划行列表（8 列，见 API.md result 接口）}。
        外层结构与 scps 同构（DECISIONS 2026-11-24）。
    """
    if mode not in ("annual", "trunc"):
        raise ValueError(f"未知求解模式: {mode}")
    expand_monthly_hydro(raw)
    is_heating = raw["system"]["timeseries"]["is_heating_t"]  # 年度供暖日历，不随 horizon 截
    full = raw["system"]["periods"]
    if horizon < full:
        raw = _truncate(raw, full, horizon)
        raw["system"]["timeseries"]["is_heating_t"] = is_heating
    raw["system"]["periods"] = horizon
    DataValidator(raw).validate()

    # 日志只写 log_file 不进终端（COPT 例外：Logging 同控终端与文件，无法只关终端）
    if solver not in _ADAPTERS:
        raise ValueError(f"未知求解器: {solver}，可选 {sorted(_ADAPTERS)}")
    model = Model(solver=_ADAPTERS[solver](mip_gap=mip_gap, log_file=log_file,
                                           console_log=False))
    costs = []
    for zone in raw["zones"]:
        for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
                   build_renewable, build_csp, build_re_integrated, build_storage,
                   build_load_and_dr):
            costs.append(fn(model, zone, raw))
        costs.append(build_network(model, zone, raw, raw))  # 返回省间互济惩罚成本（空通道 0.0）
    costs.append(build_system_constraints(model, raw, raw))  # 返回备用不足惩罚成本
    build_objective(model, costs)

    n_bin = sum(len(model.get_var(n)) for n in model.get_binary_var_names())
    logger.info("模型规模（%dh）：变量 %d（二进制 %d），约束 %d",
                horizon, model.num_vars, n_bin, model.num_constrs)

    if mode == "annual":
        FiveStageStrategy(model, total_periods=horizon, window_size=window_size,
                          step_size=step_size).run()
    elif mode == "trunc":
        TruncWindowStrategy(model, window_hours=trunc_win, step_hours=trunc_step,
                            lookahead_hours=trunc_lookahead, back_hours=trunc_back,
                            window_gap=trunc_gap, repair_radius=trunc_repair).run()
    else:
        raise ValueError(f"未知求解模式: {mode}")

    sol = SolutionExtractor(model).extract_all()
    reporter = Reporter(sol, raw)
    return {"balance": reporter.build_balance_table(), "overhaul": reporter.build_overhaul()}


def run_maintenance_plan(raw: Dict[str, Any], solver: str = "gurobi",
                         log_file: Optional[str] = None) -> Dict[str, Any]:
    """检修前置模型入口：检修规划输入进，年度检修等级与工期规划结果出。

    Args:
        raw (dict): 检修规划输入（examples/maint_plan_input.json 结构，
            输入校验在 models/maint_plan.py::_prepare 内完成）。
        solver (str): 求解器 'gurobi' / 'copt' / 'cplex' / 'highs'，默认 gurobi。
        log_file (str): 求解日志文件路径；None 关闭日志。

    Returns:
        dict: 规划结果（units 目标年度安排 / plan 8 年计划 / workload 年度工作量，
            键见 API.md 检修规划接口）。
    """
    # mip_gap 缺键时传 None，_prepare 的定位报错在求解前触发
    if solver not in _ADAPTERS:
        raise ValueError(f"未知求解器: {solver}，可选 {sorted(_ADAPTERS)}")
    model = Model(solver=_ADAPTERS[solver](mip_gap=raw.get("global", {}).get("mip_gap"),
                                           log_file=log_file, console_log=False))
    return solve_maintenance_plan(model, raw)