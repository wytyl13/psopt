#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/09 11:18
@Author  : weiyutao
@File    : run.py

psopt 算法包唯一入口（服务层与脚本共用）。
三个入口：run_optimization 主调度模型（数据 dict 进，{balance 平衡表, overhaul 检修计划, storage 储能逐时表,
thermal 火电逐时表, control_moment 控制时刻表} dict 出；
全流程：水电月度展开 → 时序截断 → 校验 → 建模 → 五阶段滚动求解 → 结果提取 → 平衡表组装）；
run_provinces 多省入口（多省输入文件路径进，逐省调 run_optimization，消纳、保供两种模式各算一遍，结果写到输入文件旁，{消纳: 路径, 保供: 路径} 出）；
run_maintenance_plan 检修前置模型（检修规划输入 dict 进，规划结果 dict 出）。
"""

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.data.loader import DataLoader, expand_monthly_hydro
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
from src.data.reserve import annotate_reserve_week_peaks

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
                     log_file: Optional[str] = None, mode: str = "trunc",
                     trunc_win: int = 72, trunc_step: int = 48, trunc_lookahead: int = 72,
                     trunc_back: int = 24, trunc_gap: float = 0.015,
                     trunc_repair: int = 12) -> Dict[str, Any]:
    """全流程求解：数据规范化 → 校验 → 建模 → 求解 → 电力平衡表。

    Args:
        raw (dict): 后端全量数据（JSON 解析结果；水电月度曲线在本函数内展开，
            备用周峰值台账也在本函数内挂到 system.static，同 DataLoader.load）。
        horizon (int): 求解时域（小时），默认 8760；小于全年时时序截断，
            供暖日历保持全年长度（检修开工可行集按全年算）。
        window_size (int): 滚动窗口长度，默认 336（仅 mode='annual'）。
        step_size (int): 滚动步长，默认 168（仅 mode='annual'）。
        mip_gap (float): MILP 相对容差，默认 0.05（仅 mode='annual'）。
        solver (str): 求解器 'gurobi' / 'copt' / 'cplex' / 'highs'，默认 gurobi。
            gurobi 且 horizon ≥ 4320 时设 Method、NodefileStart 两个参数控内存（同 scripts/run_full.py）；
            线程数统一取 src/config.py 的 SOLVER_THREADS，检修 MILP 算法取 MAINTENANCE_METHOD。
        log_file (str): 求解日志文件路径；None 关闭日志。
        mode (str): 求解模式，默认 'trunc'（截断窗口求解模式 B，MATLAB trunc 口径，全年 8760h 用；API 默认，DECISIONS 2026-12-18）；
            'annual' 为每窗解全年模型的五阶段策略（window_size、step_size、mip_gap 只在这时生效）。
        trunc_win (int): trunc 模式每窗整数决策小时数，默认 72（仅 mode='trunc'）。
        trunc_step (int): trunc 模式每次确定的前段小时数，默认 48（仅 mode='trunc'）。
        trunc_lookahead (int): trunc 模式前瞻窗口小时数，默认 72（仅 mode='trunc'）。
        trunc_back (int): trunc 模式回看窗口小时数，默认 24（仅 mode='trunc'）。
        trunc_gap (float): trunc 模式窗口子模型 MIPGap，默认 0.015（仅 mode='trunc'）。
        trunc_repair (int): trunc 模式切负荷局部修复半径（小时），默认 12（仅 mode='trunc'）。

    Returns:
        dict: {"balance": 平衡表 {"headers": 列名列表, "rows": 行数组列表},
            "overhaul": 煤电检修计划行列表（8 列，见 API.md result 接口），
            "storage": 储能逐台逐时表列表，"thermal": 火电逐台逐时表 {uid: {headers, rows}},
            "control_moment": 控制时刻表（Reporter 各 build_ 函数的说明）}。
        外层结构与 scps 同构（DECISIONS 2026-11-24）。
    """
    if mode not in ("annual", "trunc"):
        raise ValueError(f"未知求解模式: {mode}")
    expand_monthly_hydro(raw)
    annotate_reserve_week_peaks(raw["system"], raw["zones"])  # 备用周峰值按全年负荷算（同 DataLoader.load；2026-12-18 补，截断前调）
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
    if solver == "gurobi" and horizon >= 4320:  # 大算例内存保险（2026-11-11 OOM 排查结论），同 scripts/run_full.py；小算例保持默认多线程
        # 线程数不在这里设：由 GurobiAdapter 按 src/config.py 的 SOLVER_THREADS 在 env 级统一设置（2026-12-23）
        model.set_param("Method", 1)           # 双对偶单纯形：避开 barrier/并发的内存开销（模式 B 阶段 3 起 TruncWindowStrategy 改设 Method=2）
        model.set_param("NodefileStart", 0.5)  # 分支树超 0.5GB 写到当前目录的文件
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

    return build_result(model, raw)


def build_result(model: Model, raw: Dict[str, Any], sol: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """提取解并组装结果五项（run_optimization、scripts/run_full.py 共用，两处出的结构相同）。

    Args:
        model (Model): 已求解的模型容器。
        raw (dict): 建模用的数据字典。
        sol (dict): 已提取的解（SolutionExtractor.extract_all 的返回值）；None 时在这里提取。

    Returns:
        dict: 同 run_optimization 的返回值。
    """
    if sol is None:
        sol = SolutionExtractor(model).extract_all()
    reporter = Reporter(sol, raw)
    balance = reporter.build_balance_table()
    # 五项的先后同 scps 结果文件每省一段的键序（去掉不出的 order、summary），PLAN P8.2
    return {"balance": balance, "overhaul": reporter.build_overhaul(), "storage": reporter.build_storage(),
            "thermal": reporter.build_thermal(), "control_moment": reporter.build_control_moment(balance)}


def _round_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """run_optimization 返回值的取整副本（不改传进来的字典）。

    只取整逐时表（balance、storage、thermal 的数值保留 3 位小数）；控制时刻表、检修计划、储能容量不取整（同 scps 结果文件）。
    """
    def r3(v: float) -> float:
        return round(v, 3) + 0.0  # 加 0 去掉 -0.0（scps 结果文件里没有）

    prov = dict(result)
    prov["balance"] = dict(result["balance"], rows=[[r[0], *(r3(v) for v in r[1:])] for r in result["balance"]["rows"]])
    prov["storage"] = [dict(item, rows=[[r3(v) for v in r] for r in item["rows"]]) for item in result["storage"]]
    prov["thermal"] = {uid: dict(item, rows=[[t, r3(p), u] for t, p, u in item["rows"]])
                       for uid, item in result["thermal"].items()}
    return prov


def _dumps_result(result: Dict[str, Any], path: str) -> str:
    """结果序列化成一行、不带空格的 JSON 文本；含 NaN、Inf 时报 ValueError（不写文件）。"""
    try:
        return json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except ValueError as e:
        raise ValueError(f"结果含 NaN 或 Inf，不写 {path}") from e


def province_name(raw: Dict[str, Any]) -> Optional[str]:
    """一省数据里各分区的 province_id（各分区须相同且非空）；不一致或为空返回 None。"""
    names = {zone["province_id"] for zone in raw["zones"]}
    return names.pop() if len(names) == 1 else None


def write_result_json(result: Dict[str, Any], path: str, name: str) -> str:
    """把一省的结果（run_optimization 的返回值）写成结果 JSON 文件，带省名一层。

    文件内容 {省名: run_optimization 的返回值}，同 run_provinces 写的结果文件里只有一省时的样子
    （单省算例、多省算例的结果文件是同一种结构，2026-12-24）。

    Args:
        result (dict): 同 run_optimization 的返回值（balance、overhaul、storage、thermal、control_moment 五项）。
        path (str): 输出文件路径，已存在则覆盖。
        name (str): 省名（该省各分区的 province_id，见 province_name）。

    Returns:
        str: 文件路径。内容写成一行、不带空格；逐时表的数值保留 3 位小数。

    Raises:
        ValueError: 结果含 NaN、Inf（不写文件）。
    """
    Path(path).write_text(_dumps_result({name: _round_result(result)}, path), encoding="utf-8")
    return path


_MODE_LABELS = {"prediction": "消纳", "safety": "保供"}  # 业务模式 → 结果里的键、结果文件名后缀（同 scps）


def run_provinces(input_path: str, log_file: Optional[str] = None,
                  on_mode: Optional[Callable[[str], None]] = None, huji_flag: bool = False,
                  **params: Any) -> Dict[str, str]:
    """多省求解：读多省输入文件，逐省调 run_optimization，结果写到输入文件旁，返回结果文件路径。
    固定算消纳、保供两种业务模式，各算一遍、各写一份结果文件（一次任务算两种模式，PLAN P11）。

    Args:
        input_path (str): 多省输入文件路径（.json / .jsonc），最外层是数组 [{省}, …]，每个元素同 run_optimization 的 raw。
            省名取该省各分区的 province_id（各分区须相同，不同省须不同名）。
        log_file (str): 求解日志文件路径；各省、各模式共用，None 关闭日志。
        on_mode (Callable | None): 每种模式开始算之前回调一次，参数是模式名（消纳 / 保供）。
        huji_flag (bool): 只管一件事——省间互济通道的一端不在该省 zones 里时（psopt 一个省一个省建模，
            连外省的通道建不了）：False 不报错、这条通道不建模；True 报错。psopt 不做省间互济。
        **params: 同 run_optimization 的求解参数（horizon、mode、solver 等）。

    Returns:
        dict[str, str]: {消纳: 路径, 保供: 路径}（绝对路径，分隔符 /），文件名是 输入文件名 + _result_消纳.json、
            _result_保供.json（同目录）。
            文件内容 {省名: run_optimization 的返回值}，写成一行、不带空格；
            balance、storage、thermal 逐时表的数值保留 3 位小数（同 scps 结果文件）。

    Raises:
        ValueError: 文件内容不是数组；某省各分区的 province_id 不相同或为空；文件里有省名相同的省；
            huji_flag 为 True 且通道的一端不在 zones 里；
            结果含 NaN、Inf（不写文件）。其余同 run_optimization。
    """
    with open(input_path, encoding="utf-8") as f:
        provinces = json.loads(DataLoader(input_path)._strip_comments(f.read()))
    if not isinstance(provinces, list) or not provinces:
        raise ValueError(f"{input_path} 的内容必须是数组（每个元素一个省），当前 {type(provinces).__name__}")

    def once(provs: List[Dict[str, Any]], mode: str) -> Dict[str, Any]:
        """某种模式下各省各解一遍并取整。每省用深拷贝（run_optimization 会改 raw），把模式写到 system.static.mode
        ——求解逻辑以后按 raw["system"]["static"]["mode"] 是 'prediction' 还是 'safety' 走分支（run_optimization 的
        mode 参数是 trunc / annual，业务模式不放那里）。"""
        result = {}
        for i, raw in enumerate(provs, 1):
            if not isinstance(raw, dict):
                raise ValueError(f"{input_path} 第 {i} 个元素不是对象（省的数据），当前 {type(raw).__name__}")
            name = province_name(raw)
            if not name:
                raise ValueError(f"{input_path} 第 {i} 个省各分区的 province_id 须相同且非空，当前 "
                                 f"{sorted({str(zone['province_id']) for zone in raw['zones']})}")
            if name in result:
                raise ValueError(f"{input_path} 里有省名相同的省：{name}")
            raw = copy.deepcopy(raw)
            raw["system"].setdefault("static", {})["mode"] = mode  # 文件里原来写的 mode 不再看
            inter = raw.get("inter_zonal", {})
            channels = inter.get("inter_provincial_channels", [])
            zone_ids = {z["zone_id"] for z in raw["zones"]}
            bad = [ch for ch in channels if ch["from_zone"] not in zone_ids or ch["to_zone"] not in zone_ids]
            if bad and huji_flag:
                raise ValueError(f"{input_path} 第 {i} 个省 {name}：省间互济通道 {bad[0]['name']} 的一端不在 zones 里"
                                 f"（{sorted({end for ch in bad for end in (ch['from_zone'], ch['to_zone'])} - zone_ids)}）")
            inter["inter_provincial_channels"] = [ch for ch in channels if ch not in bad]
            logger.info("第 %d/%d 个省 %s：开始", i, len(provs), name)
            result[name] = run_optimization(raw, log_file=log_file, **params)
        return {name: _round_result(prov) for name, prov in result.items()}  # 只取整逐时表（同 scps 结果文件）

    def write(result: Dict[str, Any], suffix: str) -> str:
        path = Path(input_path).with_name(f"{Path(input_path).stem}_result{suffix}.json")
        path.write_text(_dumps_result(result, str(path)), encoding="utf-8")
        return Path(os.path.abspath(path)).as_posix()  # 绝对路径（化简 ..）、用 /（同 scps 的写法；相对路径按当前目录补全）

    paths = {}
    for mode, label in _MODE_LABELS.items():  # 先消纳、后保供
        if on_mode:
            on_mode(label)
        paths[label] = write(once(provinces, mode), f"_{label}")
    return paths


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