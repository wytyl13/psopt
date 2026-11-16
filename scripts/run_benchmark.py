#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/12 11:31
@Author  : weiyutao
@File    : run_benchmark.py

试验驱动脚本：按 周期×模式×求解器 矩阵顺序调 run_full.py 求解，再调 plot_results.py
绘图到同条件目录，最后汇总全部条件 meta.json 到 output/exp/summary.csv。

矩阵默认：周期 168/336/720 × 模式 annual/trunc × 求解器 gurobi/copt 共 12 跑；
gap 统一 0.015（annual 传 --mip-gap，trunc 传 --trunc-gap），窗口参数用各模式默认
（annual win/step=336/168，trunc 72/48/72/24/12），输入 JSON 用 run_full 默认。

用法：
  python scripts/run_benchmark.py                        # 全矩阵 12 跑
  python scripts/run_benchmark.py --horizons 168 --modes trunc --solvers gurobi
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXP_ROOT = REPO / "output" / "exp"
# 条件目录名规则与 run_full.py main() 一致（annual|trunc_求解器_周期h/{开跑时刻}/，
# 每次跑一个时间戳子目录；本脚本取最新的一个读 meta.json 与 csv）
def run_dir(mode: str, solver: str, horizon: int) -> Path:
    """返回该条件最新一次跑的归档子目录（求解刚完成，最新即本次）。"""
    cond = EXP_ROOT / f"{mode}_{solver}_{horizon}h"
    return max(cond.glob("*/"), key=lambda p: p.name)


def run_one(mode: str, solver: str, horizon: int, gap: float) -> dict:
    """跑一个条件：run_full 求解 → meta.json 落地 → plot_results 绘图。

    Args:
        mode: annual（调 run_full --mode solve）或 trunc。
        solver: gurobi / copt。
        horizon: 求解周期，小时。
        gap: MIP 相对容差（annual 用 --mip-gap、trunc 用 --trunc-gap）。

    Returns:
        dict: 汇总行（含 status，FAILED 时无 meta 字段）。
    """
    run_mode = "solve" if mode == "annual" else "trunc"
    cmd = [sys.executable, str(REPO / "scripts" / "run_full.py"),
           "--mode", run_mode, "--solver", solver, "--horizon", str(horizon)]
    cmd += ["--mip-gap", str(gap)] if mode == "annual" else ["--trunc-gap", str(gap)]

    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    print(f"\n===== {mode}_{solver}_{horizon}h 开始 =====")
    t0 = time.time()
    # 1. 求解：失败不炸整个矩阵，记 FAILED 行后继续
    # 子进程输出按 UTF-8 解码：text=True 默认跟 locale（Windows=GBK），遇中文求解日志会在读线程崩
    proc = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    solve_time = round(time.time() - t0, 1)
    if proc.returncode != 0:
        print(proc.stdout[-2000:] + proc.stderr[-2000:])
        return {"条件": f"{mode}_{solver}_{horizon}h", "模式": mode, "求解器": solver,
                "周期h": horizon, "gap": gap, "状态": "FAILED",
                "总耗时s": solve_time, "错误尾部": (proc.stderr or proc.stdout)[-300:]}
    rdir = run_dir(mode, solver, horizon)  # 本次跑的归档子目录
    meta = json.loads((rdir / "meta.json").read_text("utf-8"))

    # 2. 绘图到同跑次目录 figures/（失败只告警，不影响汇总行）
    plot_cmd = [sys.executable, str(REPO / "scripts" / "plot_results.py"),
                "--csv", str(rdir / meta["csv"]),
                "--out", str(rdir / "figures")]
    plot_proc = subprocess.run(plot_cmd, cwd=REPO, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
    if plot_proc.returncode != 0:
        print(f"[警告] 绘图失败：{(plot_proc.stderr or plot_proc.stdout)[-300:]}")

    # 3. 汇总行：阶段耗时并成一列（两种模式阶段名不同，统一字符串表示）
    stages = "；".join(f"{k}={v}" for k, v in meta["stage_times"].items())
    return {"条件": f"{mode}_{solver}_{horizon}h", "模式": mode, "求解器": solver,
            "周期h": horizon, "gap": gap, "变量": meta["num_vars"],
            "二进制": meta["num_bin"], "约束": meta["num_constrs"],
            "各阶段耗时s": stages, "总耗时s": meta["total_time"],
            "求解耗时s": solve_time, "成本": meta["final_cost"],
            "gap_bound": meta.get("gap_bound"), "绘图": "figures/" if plot_proc.returncode == 0 else "失败",
            "状态": "SUCCESS", "时间戳": meta["timestamp"]}


def main() -> None:
    """解析矩阵参数，顺序跑全部条件，汇总写 summary.csv 并打印。"""
    p = argparse.ArgumentParser(description="周期×模式×求解器试验矩阵")
    p.add_argument("--horizons", type=int, nargs="+", default=[168, 336, 720], help="周期列表（小时）")
    p.add_argument("--modes", choices=["annual", "trunc"], nargs="+", default=["annual", "trunc"], help="模式列表")
    p.add_argument("--solvers", choices=["gurobi", "copt", "cplex", "highs"], nargs="+", default=["gurobi", "copt"], help="求解器列表")
    p.add_argument("--gap", type=float, default=0.015, help="MIP 相对容差，默认 0.015")
    args = p.parse_args()

    EXP_ROOT.mkdir(parents=True, exist_ok=True)
    # 1. 顺序跑矩阵（两求解器 license 均单许可，禁止并发）
    rows = []
    for solver in args.solvers:
        for mode in args.modes:
            for horizon in args.horizons:
                rows.append(run_one(mode, solver, horizon, args.gap))

    # 2. 汇总：列取全部行的键并集，保持插入序
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(EXP_ROOT / "summary.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    # 3. 终端打印精简表
    print(f"\n===== 汇总（{len(rows)} 跑）→ {EXP_ROOT / 'summary.csv'} =====")
    for r in rows:
        cost = f"{r['成本']:.2f}" if isinstance(r.get("成本"), float) else "-"
        print(f"{r['条件']:<28} {r['状态']:<8} 总耗时 {r.get('总耗时s', '-'):>8}s  成本 {cost}")


if __name__ == "__main__":
    main()
