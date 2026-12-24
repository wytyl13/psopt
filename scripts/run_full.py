#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 17:15
@Author  : weiyutao
@File    : run_full.py

全系统脚本：构建全部模块（电源×9 + 储能×4 + 负荷/DR + 网络 + 系统约束 + 目标），
三种模式共用同一次构建：
  lp 模式    —— 导出 LP 文件后退出（write 不受 license 规模限制）
  solve 模式 —— 模式 A：五阶段滚动求解（每窗解全年模型，仅切整数性）
  trunc 模式 —— 模式 B：截断窗口求解（每窗只解截断子模型，全年 8760h 用）

用法：
  python scripts/run_full.py --mode lp --horizon 720                    （导出 LP 后退出）
  python scripts/run_full.py --mode solve --horizon 720 --win 336 --step 168
  python scripts/run_full.py --mode trunc --horizon 8760                （模式 B）
  python scripts/run_full.py                                            （默认 solve 全年 8760，耗时长）

参数：
  --horizon  求解时域小时数，默认 8760；短于全年时时序截断、供暖日历保留全年
  --solver   gurobi（默认）/ copt / cplex / highs（开源）
  solve 模式：--win 滚动窗口长（默认 336）、--step 滚动步长（默认 168）、
              --mip-gap MILP 相对容差（默认 0.05）
  trunc 模式：--trunc-win/--trunc-step/--trunc-lookahead/--trunc-back
              （默认 72/48/72/24，即 MATLAB trunc 口径）、--trunc-gap 窗口 MIPGap（默认 0.015）、
              --trunc-repair 切负荷修复半径小时（默认 12）
              --trunc-save-bin  窗口子模型存成 COPT bin（仅 --solver copt，默认不存；存到本次输出目录
                                win_bin/win{首}-{末}.bin，回退档覆盖窗口档，全周期回退档不存）
  求解器日志不打印终端，实时写入 output/solve_*.log（COPT 终端无法静默）
"""

import argparse
import csv
import json
import logging
import os
import sys
import time
from pathlib import Path
import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.data.loader import DataLoader
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.solver.copt_adapter import CoptAdapter
from src.solver.cplex_adapter import CplexAdapter
from src.solver.highs_adapter import HighsAdapter

# 求解器名 → 适配器；非法名统一报错（与 src/run.py 同口径）
_ADAPTERS = {"gurobi": GurobiAdapter, "copt": CoptAdapter, "cplex": CplexAdapter,
             "highs": HighsAdapter}
from src.solution.extractor import SolutionExtractor
from src.solution.reporter import Reporter
from src.run import build_result, province_name, write_result_json
from src.models import (
    build_objective,
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated, build_storage,
    build_load_and_dr, build_network, build_system_constraints,
)
from src.simulation.strategy import FiveStageStrategy
from src.simulation.trunc_strategy import TruncWindowStrategy


# ─────────────────────────────────────────────────────────────────────────────
# 时序截取工具
# ─────────────────────────────────────────────────────────────────────────────

def truncate(obj, full: int, n: int):
    """长度等于全年的时序截到 n，其余结构递归（同 check_one 做法）。

    Args:
        obj: 任意结构的数据（dict / list / 标量）。
        full (int): 全年长度（8760），仅该长度的 list 被截断。
        n (int): 截取后的时域长度。

    Returns:
        截断后的同结构数据。
    """
    if isinstance(obj, dict):
        return {k: truncate(v, full, n) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:n] if len(obj) == full else [truncate(v, full, n) for v in obj]
    return obj


# ─────────────────────────────────────────────────────────────────────────────
# 全系统模型构建
# ─────────────────────────────────────────────────────────────────────────────

def build_full_model(horizon: int, log_file: str = None, console_log: bool = True,
                     mip_gap: float = 0.05, solver: str = "gurobi", input_path: str = None):
    """构建全系统模型（全部模块），返回模型容器与截断后的数据。

    Args:
        horizon (int): 求解时域（小时）；小于全年时截断时序，
            供暖日历保持全年长度（检修开工可行集按全年算）。
        log_file (str): 求解日志文件路径；None 关闭日志。
        input_path (str): 输入数据文件（.json/.jsonc）；None 用原默认路径。
        mip_gap (float): MILP 相对容差。
        solver (str): 求解器（'gurobi' / 'copt' / 'cplex' / 'highs'）。

    Returns:
        tuple: (model, raw) —— Model 容器与截断后的全量数据字典。
    """
    if input_path is None:
        input_path = str(Path(__file__).resolve().parents[2] / "scps" / "examples"
                         / "hainan_kushui_2030_prediction_shortage_noplan.jsonc")
    raw = DataLoader(input_path, is_local_dev=True).load()
    is_heating = raw["system"]["timeseries"]["is_heating_t"]  # 年度供暖日历，不随 horizon 截
    full = raw["system"]["periods"]
    if horizon < full:
        raw = truncate(raw, full, horizon)
        raw["system"]["timeseries"]["is_heating_t"] = is_heating
    raw["system"]["periods"] = horizon
    DataValidator(raw).validate()

    # console_log 仅 Gurobi 生效；COPT 的 Logging 同控终端与文件，无法只关终端
    if solver not in _ADAPTERS:
        raise ValueError(f"未知求解器: {solver}，可选 {sorted(_ADAPTERS)}")
    model = Model(solver=_ADAPTERS[solver](mip_gap=mip_gap, log_file=log_file,
                                           console_log=console_log))
    def _timed(fn, *args):
        t0 = time.time()
        cost = fn(*args)
        print(f"[建模] {fn.__name__} {time.time() - t0:.1f}s，累计行 {model.num_constrs}", flush=True)
        return cost

    costs = []
    for zone in raw["zones"]:
        for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
                   build_renewable, build_csp, build_re_integrated, build_storage,
                   build_load_and_dr):
            costs.append(_timed(fn, model, zone, raw))
        costs.append(_timed(build_network, model, zone, raw, raw))  # 返回省间互济惩罚成本（空通道 0.0）
    costs.append(_timed(build_system_constraints, model, raw, raw))  # 返回备用不足惩罚成本
    build_objective(model, costs)
    return model, raw


# ─────────────────────────────────────────────────────────────────────────────
# 命令行入口
# ─────────────────────────────────────────────────────────────────────────────

def main():
    """解析命令行参数，lp 模式导出 LP 后退出，solve 模式过 5 阶段求解。

    参数（全部 -- 可选）：--mode（lp/solve/trunc，默认 solve）、--horizon（默认 8760）、
    --solver（gurobi/copt/cplex/highs，默认 gurobi；窗口预算单位 Gurobi=work、COPT/CPLEX/HiGHS=秒）；
    solve 模式 --win/--step（默认 336/168）、--mip-gap（默认 0.05）；
    trunc 模式 --trunc-win/--trunc-step/--trunc-lookahead/--trunc-back（默认 72/48/72/24）、
    --trunc-gap（默认 0.015）、--trunc-repair（默认 12）、--trunc-save-bin（窗口子模型存 COPT bin，
    仅 solver=copt，默认不存）。
    solve/trunc 输出（log/csv/平衡表/结果 JSON/meta.json）归档到 output/exp/{模式}_{求解器}_{周期}h/{开跑时刻}/；
    结果 JSON（*_result.json）为 {省名: run_optimization 的返回值}（balance、overhaul、storage、thermal、control_moment），同 run_provinces；
    lp 模式写 output/ 根。求解器日志实时写 log 文件，不打印终端（COPT 例外，终端无法静默）。

    Returns:
        None
    """
    p = argparse.ArgumentParser(description="全系统构建/求解脚本")
    p.add_argument("--mode", default="solve", choices=["lp", "solve", "trunc"],
                   help="lp 导出 LP / solve 五阶段求解（每窗解全年）/ trunc 截断窗口求解（模式 B）")
    p.add_argument("--horizon", type=int, default=8760, help="求解时域（小时），默认全年 8760")
    p.add_argument("--win", type=int, default=336, help="solve：滚动窗口长度，默认 336")
    p.add_argument("--step", type=int, default=168, help="solve：滚动步长，默认 168")
    p.add_argument("--mip-gap", type=float, default=0.05, help="solve：MILP 相对容差，默认 0.05")
    p.add_argument("--solver", default="gurobi", choices=["gurobi", "copt", "cplex", "highs"], help="求解器，默认 gurobi")
    p.add_argument("--trunc-win", type=int, default=72, help="trunc：每窗整数决策小时数，默认 72")
    p.add_argument("--trunc-step", type=int, default=48, help="trunc：每次确定的前段小时数，默认 48")
    p.add_argument("--trunc-lookahead", type=int, default=72,
                   help="trunc：前瞻小时数（连续可调、整数松弛），默认 72")
    p.add_argument("--trunc-back", type=int, default=24,
                   help="trunc：回看小时数（已定小时连续量仍可调），默认 24")
    p.add_argument("--trunc-gap", type=float, default=0.015, help="trunc：窗口子模型 MIPGap，默认 0.015")
    p.add_argument("--trunc-repair", type=int, default=12,
                   help="trunc：切负荷修复半径（小时），默认 12")
    p.add_argument("--trunc-save-bin", action="store_true",
                   help="trunc：窗口子模型存成 COPT bin 到本次输出目录 win_bin/（仅 --solver copt；"
                        "回退档覆盖窗口档，全周期回退档不存），默认不存")
    p.add_argument("--input", default=None,
                   help="输入数据文件（.json/.jsonc）；默认仍是原 scps 路径")
    p.add_argument("--threads", type=int, default=None,
                   help="gurobi 线程数（主模型与截断子模型统一）；默认不传，用 src/config.py 的 SOLVER_THREADS")
    p.add_argument("--tag", default="", help="输出子目录前缀（算例名等），便于区分多次运行")
    args = p.parse_args()
    if args.trunc_save_bin and (args.mode != "trunc" or args.solver != "copt"):
        p.error("--trunc-save-bin 只用于 --mode trunc --solver copt（bin 是 COPT 专属格式）")
    t0 = time.time()

    if args.mode == "trunc":
        print(f"trunc: window_gap = {args.trunc_gap} （窗口子模型 MIPGap）")
    else:
        print(f"mip_gap = {args.mip_gap}")
    # 试验归档：solve/trunc 结果按条件归到 output/exp/{模式}_{求解器}_{周期}h/{开跑时刻}/
    # 每次跑一个子目录，全部产物（含 meta.json、figures）互不覆盖；
    # lp 模式仍写 output/ 根（full_{horizon}.lp 是 LP 比对用固定路径）
    if args.mode == "lp":
        out_dir = "output"
    else:
        mode_name = "annual" if args.mode == "solve" else "trunc"
        stamp = f"{args.tag}_{datetime.datetime.now():%Y%m%d_%H%M%S}" if args.tag else f"{datetime.datetime.now():%Y%m%d_%H%M%S}"
        out_dir = f"output/exp/{mode_name}_{args.solver}_{args.horizon}h/{stamp}"
        os.makedirs(out_dir, exist_ok=True)
    log_path = f"{out_dir}/solve_{args.horizon}_{args.solver}_{datetime.datetime.now():%Y%m%d_%H%M%S}.log"
    if args.mode == "trunc" and not os.environ.get("PSOPT_TRUNC_CKPT"):
        os.environ["PSOPT_TRUNC_CKPT"] = os.path.join(out_dir, "trunc_ckpt.npz")  # 每次运行目录独立，崩了可原命令续跑
    # 日志参数经 adapter 在 env 级设置（start 前无终端回显）；终端不打求解器日志
    model, raw = build_full_model(args.horizon,
                                log_file=None if args.mode == "lp" else log_path,
                                console_log=False,
                                mip_gap=args.mip_gap,
                                solver=args.solver,
                                input_path=args.input)
    t_build = time.time() - t0
    n_bin = sum(len(model.get_var(n)) for n in model.get_binary_var_names())
    print(f"模型规模（{args.horizon}h）：变量 {model.num_vars}（二进制 {n_bin}），约束 {model.num_constrs}")

    # 大算例内存保险（2026-11-11 OOM 排查结论）：Method/NodefileStart 仅 gurobi + ≥4320h 生效，
    # 为 Gurobi 专属参数名，COPT 不认。线程数不再在这里设：默认取 src/config.py 的 SOLVER_THREADS，
    # --threads 显式传入时覆盖（主模型与截断子模型一起改），2026-12-23
    if args.solver == "gurobi":
        if args.threads:
            model.set_param("Threads", args.threads)
            model.solver.threads = args.threads
        print(f"Gurobi 线程数：{model.solver.threads}")
    if args.solver == "gurobi" and args.horizon >= 4320:
        model.set_param("Method", 1)           # 双对偶单纯形：避开 barrier/并发的内存开销（LP 仍单线程，多线程只作用于 MIP 分支）。
                                                # 只管到检修 MILP 为止：模式 B 阶段 3 起 TruncWindowStrategy 改设 Method=2（障碍法 + 交叉）
        model.set_param("NodefileStart", 0.5)  # 分支树超 0.5GB 落盘（落当前目录，崩了手动清）

    if args.mode == "lp":
        out = f"output/full_{args.horizon}.lp"
        model.write_lp(out)
        print(f"written: {out}")
        return

    print(f"求解日志: {log_path}")
    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(log_path, encoding="utf-8")])
    if args.mode == "trunc":
        strategy = TruncWindowStrategy(model, window_hours=args.trunc_win, step_hours=args.trunc_step,
                                       lookahead_hours=args.trunc_lookahead, back_hours=args.trunc_back,
                                       window_gap=args.trunc_gap, repair_radius=args.trunc_repair,
                                       bin_dir=f"{out_dir}/win_bin" if args.trunc_save_bin else None)
        trunc_result = strategy.run()
    else:
        strategy = FiveStageStrategy(model, total_periods=args.horizon,
                                     window_size=args.win, step_size=args.step)
        strategy.run()
        trunc_result = None

    # 求解结果全量提取并保存为单个 CSV 长表（变量组/设备/时段/段/取值），供 reporter/validator 取数
    # 第 4 列「段」承接键宽 3 的变量组（煤耗折线 delta_coal 键 (uid,t,段)），其余行留空
    sol = SolutionExtractor(model).extract_all()
    sol_path = log_path.replace(".log", ".csv")
    with open(sol_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["变量组", "设备", "时段", "段", "取值"])
        for name, v in sol.items():
            if isinstance(v, dict):
                for key, val in v.items():
                    w.writerow([name, key[0], key[1] if len(key) > 1 else "",
                                key[2] if len(key) > 2 else "", val])
            else:
                w.writerow([name, "", "", "", v])
    print(f"结果已保存: {sol_path}")

    # 电力平衡表（doc/电力平衡表.xlsx 模板格式）
    Reporter(sol, raw).export_balance_table(log_path.replace(".log", "_平衡表.xlsx"))
    print(f"平衡表已保存: {log_path.replace('.log', '_平衡表.xlsx')}")

    # 逐窗统计（窗口首/末小时、释放段起点、整数列数、耗时 s、gap、行数、列数、是否全周期回退）
    if trunc_result and trunc_result.get("window_stats"):
        with open(f"{out_dir}/window_stats.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["窗口首h", "窗口末h", "释放段起点h", "整数列数", "耗时s", "gap", "行数", "列数", "全周期回退"])
            for r in trunc_result["window_stats"]:
                w.writerow(r)
        print(f"逐窗统计已保存: {out_dir}/window_stats.csv")

    # 结果 JSON（2026-12-24 加）：{省名: run_optimization 的返回值}，同 run_provinces 写的结果文件
    # （省名 = 各分区的 province_id；省名下面是 balance、overhaul、storage、thermal、control_moment 五项）；
    # 逐时表数值保留 3 位小数、写成一行，同 run_provinces
    result_json_path = log_path.replace(".log", "_result.json")
    name = province_name(raw)
    if not name:
        raise ValueError(f"各分区的 province_id 须相同且非空，当前 "
                         f"{sorted({str(zone['province_id']) for zone in raw['zones']})}")
    write_result_json(build_result(model, raw, sol), result_json_path, name)
    print(f"结果 JSON 已保存: {result_json_path}")

    # meta.json：本条件机读档案（run_benchmark 汇总用；失败时不写，由驱动方记 FAILED）
    meta = {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "input": os.path.abspath(args.input) if args.input else None,
        "threads": model.solver.threads if args.solver == "gurobi" else None,
        "build_time": round(t_build, 1),
        "mode": "annual" if args.mode == "solve" else args.mode,
        "solver": args.solver,
        "horizon": args.horizon,
        "gap": args.trunc_gap if args.mode == "trunc" else args.mip_gap,
        "window": ({"trunc_win": args.trunc_win, "trunc_step": args.trunc_step,
                    "trunc_lookahead": args.trunc_lookahead, "trunc_back": args.trunc_back,
                    "trunc_repair": args.trunc_repair} if args.mode == "trunc"
                   else {"win": args.win, "step": args.step}),
        "num_vars": model.num_vars, "num_bin": n_bin, "num_constrs": model.num_constrs,
        "stage_times": strategy.stage_times,
        "final_cost": strategy.final_cost,
        "gap_bound": trunc_result["gap_bound"] if trunc_result else None,
        "repair_applied": trunc_result["repair_applied"] if trunc_result else None,
        "reserve_repair_applied": trunc_result["reserve_repair_applied"] if trunc_result else None,
        "reserve_short_hours_before": trunc_result["reserve_short_hours_before"] if trunc_result else None,
        "reserve_short_hours_after": trunc_result["reserve_short_hours_after"] if trunc_result else None,
        "total_time": round(time.time() - t0, 1),
        "status": "SUCCESS",
        "log": os.path.basename(log_path), "csv": os.path.basename(sol_path),
        "result_json": os.path.basename(result_json_path),
    }
    with open(f"{out_dir}/meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()