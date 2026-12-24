#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/12/23
@File    : config.py

求解器默认设置。要改默认值只改这个文件；这两个值不在接口和命令行参数里开放。
"""

# 所有求解阶段（全周期 LP、检修 MILP、窗口子模型、固定 LP、修正）统一使用的 Gurobi 线程数。
# 2026-12-23 实测（8760h，AMD 9950X 16 核）：8 线程在几乎每个阶段都不慢于 16 线程，窗口阶段快 1~2 倍。
SOLVER_THREADS = 8

# 检修 MILP（阶段 2）根松弛的 Gurobi 算法，同对方主脚本的 maintenanceMethod：
#   2 = 障碍法（分支节点用对偶单纯形 NodeMethod=1），缺电算例可以解出来；
#   1 = 对偶单纯形（原设置，缺电算例上根松弛解不完）。
# 只作用于检修 MILP 这一步，解完恢复主模型原来的 Method。
MAINTENANCE_METHOD = 2
