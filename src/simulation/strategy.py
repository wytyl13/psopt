#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 09:53
@Author  : niyilong and weiyutao
@File    : strategy.py

5 阶段求解策略总控模块：滚动生成全年二进制启停框架并复解 LP。

阶段：
- 1 全年 LP 体检（整数松弛，验证可行性）
- 2 滚动 MILP（窗内二进制、窗外连续，逐窗采信前 step_size 时段）
- 3 固定启停的全年 LP
- 4 失负荷热点时段局部 MILP 微调
- 5 固定启停的最终全年 LP

对应文档：
- Word《全部模型汇总-1106(5)》3 五阶段加速求解流程
- MATLAB doc/matlab/synergy_hainan_30_quick.m：五 快速求解 L1633–2031、
  窗口与策略参数设置 L69–103
"""

import logging
import time
from typing import Dict
import numpy as np

from ..core.model import Model
from .rolling_window import RollingWindow

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 五阶段求解策略总控
# ─────────────────────────────────────────────────────────────────────────────

class FiveStageStrategy:
    """5 阶段求解策略调度器：持有模型容器与滚动窗口，按阶段顺序求解并保存全年启停框架。"""

    def __init__(self, model: Model, total_periods: int, window_size: int = 336, step_size: int = 168) -> None:
        """初始化策略与滚动窗口。

        Args:
            model (Model): 已构建完约束的模型容器。
            total_periods (int): 总时段数（全年按小时为 8760）。
            window_size (int): 滚动窗口大小（小时）。
            step_size (int): 滚动步长（小时）。

        Returns:
            None
        """
        self.model = model
        self.total_periods = total_periods
        self.roller = RollingWindow(total_periods=total_periods, window_size=window_size, step_size=step_size)

        # 登记全部二进制变量组字典（含启停、充放模式、需求响应，因为数据是Var对象，所以使用字典存储），阶段 2~5 共用
        self.binary_groups = {n: model.get_var(n) for n in model.get_binary_var_names()} # {"u_coal": {('U1', 0): Var(u_coal_U1_0), ('U1', 1): Var(u_coal_U1_1), ('U1', 2): Var(u_coal_U1_2)}, ...}

        # 行号表：(变量组名, 设备) -> 矩阵行号
        self._row_of: Dict[tuple, int] = {}
        row = 0
        for name, var_dict in self.binary_groups.items(): # name: u_coal, var_dict: {('U1', 0): Var(u_coal_U1_0), ('U1', 1): Var(u_coal_U1_1), ('U1', 2): Var(u_coal_U1_2)}, ...}
            for key in var_dict: # key: ('U1', 0)
                if (name, key[0]) not in self._row_of: # (u_coal, U1)
                    self._row_of[(name, key[0])] = row
                    row += 1

        # 二进制解值矩阵：一行一个 (组, 设备)，一列一个时段；Nan表示尚未写入。
        # 用于存储阶段2、3、4的结果（因为存储的是浮点数，所以直接使用矩阵存储）
        self.u_solution = np.full((row, total_periods), np.nan)

        # 阶段耗时（秒，键 "阶段1"~"阶段5"）与最终成本：run() 结束时填，供 run_full 写 meta.json
        self.stage_times: Dict[str, float] = {}
        self.final_cost = None


    def run(self) -> None:
        """执行完整的 5 阶段流程。

        Returns:
            None
        """
        logger.info("========== 开始 5 阶段求解 ==========")

        # 1. 全年 LP 体检，确认模型可行
        t0 = time.time()
        self.stage1_lp_check()
        self.stage_times["阶段1_LP体检"] = round(time.time() - t0, 1)

        # 2. 滚动 MILP，生成全年启停框架
        t0 = time.time()
        self.stage2_rolling_milp()
        self.stage_times["阶段2_滚动MILP"] = round(time.time() - t0, 1)

        # 3. 固定启停，求解全年 LP
        t0 = time.time()
        self.stage3_annual_lp()
        self.stage_times["阶段3_全年LP"] = round(time.time() - t0, 1)

        # 4. 热点时段局部 MILP 微调
        t0 = time.time()
        self.stage4_hotspot_milp()
        self.stage_times["阶段4_热点微调"] = round(time.time() - t0, 1)

        # 5. 最终全年 LP
        t0 = time.time()
        self.stage5_final_lp()
        self.stage_times["阶段5_最终LP"] = round(time.time() - t0, 1)

        self.final_cost = self.model.get_objval()
        logger.info("========== 5 阶段求解完成 ==========")


    def _check_status(self, stage: str, status: str) -> None:
        """求解状态不在白名单内即抛错，把失败挡在发生处。

        Args:
            stage (str): 阶段描述（用于报错定位，如 "阶段 2 窗口 3（时段 336~672）"）。
            status (str): solve 返回的状态码。

        Returns:
            None
        """
        if status not in ["OPTIMAL", "TIME_LIMIT"]:
            raise RuntimeError(f"[{stage}] 求解失败，模型不可行或出现异常，状态码{status}")


    def _log_solve(self, tag: str, status: str, t0: float, milp: bool = False) -> None:
        """输出一次求解摘要：状态 / 成本 / gap / 耗时秒。

        Args:
            tag (str): 求解标识（如 "阶段 1"、"窗口 3/10"）。
            status (str): solve 返回的状态码。
            t0 (float): 起始时刻（time.time()）。
            milp (bool): 是否 MILP 求解；LP 无 gap 概念（COPT 的 bestbnd 对 LP 恒 0，会误显 100%），显示 "-"。

        Returns:
            None
        """
        obj = self.model.get_objval()
        cost = f"{obj:.2f}" if obj is not None else "-"
        gap = self.model.get_mip_gap() if milp else None
        gap_s = f"{gap*100:.2f}%" if gap is not None else "-"
        logger.info(f"[{tag}] 状态 {status} | 成本 {cost} | gap {gap_s} | 耗时 {time.time()-t0:.1f}s")


    def stage1_lp_check(self) -> None:
        """全年 LP 体检：将所有 0-1 变量松弛为连续变量，快速判断系统是否存在物理上的不可行性。

        Returns:
            None
        """
        logger.info("[阶段 1] 正在执行全年 LP 体检...")
        t0 = time.time()

        # 1. 松弛模型中的所有整数变量为连续变量。
        self.model.relax_integers()

        # 2. 求解 LP，状态异常即终止
        status = self.model.solve()

        self._check_status("阶段 1", status)

        self._log_solve("阶段 1", status, t0)
        # 整数性留待阶段 2 按窗口分批恢复，控制每次求解的整数规模


    def stage2_rolling_milp(self) -> None:
        """滚动 MILP 生成全年启停框架。

        整年 MILP 无法直接求解，按窗口滚动：每窗只把窗内二值变量设为二进制
        （窗外保持连续），求解后把当前窗口前 step_size 个时段的二值解记录下来，
        逐窗推进直至覆盖全年。

        Returns:
            None: 结果存入 self.u_solution。
        """
        logger.info("[阶段 2] 开始滚动 MILP 求解...")

        # 1. (8760/336, 2) 生成全部滚动窗口
        windows = self.roller.get_windows() # [(0, 336), (168, 504), (336, 672), ..., (8424, 8760)]

        for w_idx, (start_t, end_t) in enumerate(windows):
            logger.info(f"  正在求解窗口 {w_idx+1}/{len(windows)}: 时段 {start_t} ~ {end_t}")
            t0 = time.time()

            # 2. 窗内二进制恢复 'B'、窗外 'C'；已采信时段（t < start_t）按 u_solution 固定住，历史成为后窗硬约束
            for name, var_dict in self.binary_groups.items():
                for key, var in var_dict.items(): # key: ('U1', 0), var: Var(u_coal_U1_0)
                    self.model.set_vtype(var, 'B' if start_t <= key[1] < end_t else 'C')
                    if key[1] < start_t:
                        self.model.fix(var, round(self.u_solution[self._row_of[(name, key[0])], key[1]]))

            # 3. 求解全年 LP
            status = self.model.solve()
            self._check_status(f"阶段 2 窗口 {w_idx+1}（时段 {start_t}~{end_t}）", status)
            
            # 4. 截取本窗口可信时段的二进制值存入 self.u_solution：每窗口只信前 step_size 个时段，末窗截到 end_t 以覆盖全年尾部
            trusted_end = end_t if w_idx == len(windows) - 1 else start_t + self.roller.step_size
            for name, var_dict in self.binary_groups.items(): # name: u_coal, var_dict: ...
                for key, var in var_dict.items():
                    if start_t <= key[1] < trusted_end:
                        self.u_solution[self._row_of[(name, key[0])], key[1]] = self.model.get_value(var) # (Σ每个二进制变量组×该组的设备数, T)[[1.0， 1.0， 1.0], [0.0， 1.0， 1.0], [0.0， 1.0， 0.0]]

            self._log_solve(f"窗口 {w_idx+1}/{len(windows)}", status, t0, milp=True)

        logger.info("[阶段 2] 滚动 MILP 完成，二进制框架已生成。")


    def stage3_annual_lp(self) -> None:
        """固定启停（设置上下限为相同的固定二值）并设置所有二值变量为连续变量，重新求全年 LP。

        此时模型退化为纯线性规划，求解速度快。

        Returns:
            None
        """
        logger.info("[阶段 3] 正在固定启停并求解全年 LP...")
        t0 = time.time()

        # 1. 将阶段 2 保存的二进制取值固定到变量（四舍五入防数值误差，虽然是二值变量，但是求解器返回的二进制是带数值误差的浮点0.99998）
        for name, var_dict in self.binary_groups.items():
            for key, var in var_dict.items():
                val = self.u_solution[self._row_of[(name, key[0])], key[1]]
                
                # fix(var, 1.0) 上下界取值均为1.0
                self.model.fix(var, round(val))
                
                # 更改变量类型为C
                self.model.set_vtype(var, 'C')

        # 2. 求解全年 LP
        status = self.model.solve()
        self._check_status("阶段 3", status)

        self._log_solve("阶段 3", status, t0)


    def stage4_hotspot_milp(self) -> None:
        """识别热点时段，局部重新开放整数变量。

        阶段 2 滚动窗口可能导致“短视”，本阶段在极端情况（如失负荷、大量弃电）下重新微调启停。

        Returns:
            None: 无热点时段时跳过局部求解。
        """
        logger.info("[阶段 4] 正在执行热点时段局部 MILP...")
        t0 = time.time()

        # 1. 找出阶段 3 中失负荷 > 0 的热点时段（简化逻辑，实际工程可通过 P_max - P 等指标识别）
        try:
            p_shed = self.model.get_var("P_shed") # {(0,): Var(P_shed_0), (1,): Var(P_shed_1), (2,): Var(P_shed_2), ...}
        except KeyError:
            p_shed = {} # 模型未建 load 模块（单模块策略测试）时无切负荷概念，无热点
        
        hotspot_times = set()
        for key, var in p_shed.items():
            if self.model.get_value(var) > 1e-5:
                # 这小时是切了电
                hotspot_times.add(key[1])

        logger.info(f"  发现 {len(hotspot_times)} 个热点时段，正在重新开放整数变量...")

        # 2. 热点时段（切了电的时间）的二进制变量解除固定，并设置类型为二进制
        for name, var_dict in self.binary_groups.items():
            for key, var in var_dict.items():
                if key[1] in hotspot_times and name != "v_mt_coal": # 检修开工不参与热点微调
                    self.model.unfix(var)
                    self.model.set_vtype(var, 'B')
                
        # 3. 无热点直接收工，有热点重新求解
        if not hotspot_times:
            logger.info(f"[阶段 4] 未发现热点时段，跳过局部求解。耗时 {time.time()-t0:.1f}s")
            return
        status = self.model.solve()
        self._check_status("阶段 4", status)
        self._log_solve("阶段 4", status, t0, milp=True)


    def stage5_final_lp(self) -> None:
        """最终全年 LP + 校验。

        Returns:
            None
        """
        logger.info("[阶段 5] 正在执行最终全年 LP 与校验...")
        t0 = time.time()

        # 1. 将全部二进制变量按当前解取整固定（取整，转回连续）
        for var_dict in self.binary_groups.values():
            for key, var in var_dict.items():
                self.model.fix(var, round(self.model.get_value(var)))
                self.model.set_vtype(var, 'C')

        # 2. 求解最终全年 LP
        status = self.model.solve()
        self._check_status("阶段 5", status)
        self._log_solve("阶段 5", status, t0)
