#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/11 10:20
@Author  : weiyutao
@File    : plot_results.py

结果绘图脚本：读 run_full.py 输出的解 CSV + 原始 JSON，画全部结果图与输入概览图，
png 输出到 output/figures/<csv 文件名>/ 目录。

用法：
  python scripts/plot_results.py --csv output/solve_336_gurobi_20261111_094831.csv
  python scripts/plot_results.py --csv ... --json 其他数据.json --out 自定义目录

01_成本构成、11_度电成本、12_分设备电价未实现（成本段合计与投资/折现率不在
解 CSV 与 JSON 中），见 src/solution/plotting.py 模块说明。
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.data.loader import DataLoader
from src.solution.plotting import (
    ResultsPlotter, load_solution_csv, plot_input_overview, solution_horizon,
)


def main() -> None:
    """解析命令行参数，画全部结果图与输入概览图，打印保存清单。"""
    p = argparse.ArgumentParser(description="结果绘图脚本（解 CSV + 原始 JSON → png）")
    p.add_argument("--csv", required=True, help="run_full.py 输出的解 CSV 路径")
    p.add_argument("--json", default=r"examples/psopt_data_1030_已填充_标注版(1).json",
                   help="原始数据 JSON 路径")
    p.add_argument("--out", default=None,
                   help="png 输出目录，默认 output/figures/<csv 文件名>/")
    args = p.parse_args()

    # 1. 读解 CSV 与原始 JSON，推断时域长度
    sol = load_solution_csv(args.csv)
    raw = DataLoader(args.json, is_local_dev=True).load()
    T = solution_horizon(sol)
    out_dir = args.out or os.path.join(
        "output", "figures", os.path.splitext(os.path.basename(args.csv))[0])

    # 2. 画结果图（解 + 输入参数）与输入概览图（仅输入数据）
    plotter = ResultsPlotter(sol, raw, T)
    saved = plotter.plot_all(out_dir)
    saved += plot_input_overview(raw, out_dir)

    print(f"T = {T} 小时，共保存 {len(saved)} 张图 → {out_dir}/")
    for path in saved:
        print(f"  {os.path.basename(path)}")
    print("未实现：01_成本构成 / 11_度电成本 / 12_分设备电价"
          "（成本段合计与投资折现率不在解 CSV 与 JSON 中）")


if __name__ == "__main__":
    main()
