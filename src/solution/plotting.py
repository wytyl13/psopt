#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/11 11:30
@Author  : weiyutao
@File    : plotting.py

结果与输入概览绘图模块，图种与 MATLAB 绘图脚本一一对应
（doc/matlab/plot_hainan_results.m 2026-11-11 版，即协作者「优化模型(3)」包）：
- 00_设备堆叠_1、02_火电出力（逐台实际出力热图）、03_抽水蓄能（逐台出力+状态+SOC）、
  04_独立储能、06_设备出力统计（电量占比饼图+利用小时/利用率柱图）、07_新能源消纳汇总、
  09_水电运行（含最大可提供热备用）、10_失负荷、13_需求响应实际作用、14_备用运行
  （含最大可提供备用红线）、15_氢储能、16_压缩空气储能、17_检修安排（五类）、
  17_煤电完整检修安排（甘特）、18_光热电站、19_新能源友好电站
- 01_成本构成、11_度电成本、12_分设备电价（2026-11-12 实现）：四段费用（年化投资/
  固定运维/燃料及变动/排放）逐台重算，公式同各模块目标函数成本段按解值代入（煤电
  燃料按模型折线 δ 取解值，同 MATLAB value(F_th) 口径）；年化投资 = 单位投资×容量×
  CRF×T/8760（CRF=r/(1-(1+r)^-n)，r=0 取 1/n；synergy_hainan_30_quick.m L1605-1610、
  L2126-2132），inv_cost/lifetime_years/discount_rate 三键 2026-11-12 入 JSON，不进调度目标
- 输入概览图对应 doc/matlab/plot_input_overview.m：输入01_设备装机与分区、
  输入02_储能与友好电站配置、输入03_负荷与风光资源

数据来源：run_full.py 输出的解 CSV（load_solution_csv 重建变量组字典）+
DataLoader.load() 的原始 JSON（静态参数、输入曲线、外生检修计划）。
功率单位万千瓦、电量万千瓦时，与模型一致；输出 png 到指定目录。
"""

import csv
import datetime
import math
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap, LinearSegmentedColormap
from matplotlib.patches import Patch

from ..data.reserve import group_reserve_zones, reserve_demands

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False


# ─────────────────────────────────────────────────────────────────────────────
# 解 CSV 读取与通用绘图工具
# ─────────────────────────────────────────────────────────────────────────────

def load_solution_csv(path: str) -> Dict[str, Any]:
    """读 run_full.py 输出的解 CSV 长表，重建 {变量组: {索引元组: 取值}} 字典。

    标量变量组直接映射为 {变量组: float}；索引键按 设备/时段/段 三列非空部分重建，
    时段与段两列还原为 int。

    Args:
        path (str): 解 CSV 文件路径。

    Returns:
        Dict[str, Any]: 与 SolutionExtractor.extract_all() 同构的解字典。
    """
    sol: Dict[str, Any] = {}
    with open(path, encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        next(reader)  # 表头
        for name, dev, t, seg, val in reader:
            if not name:
                continue
            if dev == "":
                sol[name] = float(val)
                continue
            key = (dev,) + tuple(int(x) for x in (t, seg) if x != "")
            sol.setdefault(name, {})
            sol[name][key] = float(val)
    return sol


def solution_horizon(sol: Dict[str, Any]) -> int:
    """从解字典推断求解时域 T（取首个键为 (设备, 时段) 的常规变量组的最大时段 + 1）。

    Args:
        sol (Dict[str, Any]): load_solution_csv 的返回值。

    Returns:
        int: 时域小时数 T。
    """
    for name in ("actual_load", "P_shed", "u_coal", "P_coal", "P_gas", "P_nuc", "P_hydro"):
        group = sol.get(name)
        if isinstance(group, dict) and group:
            return 1 + max(key[1] for key in group)
    raise ValueError("解 CSV 缺少 actual_load/P_shed/u_coal 等变量组，无法确定时域长度")


def _save(fig, out_dir: str, name: str) -> str:
    """保存 png 并关闭图窗，返回文件路径。"""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name + ".png")
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    return path


def _style(ax) -> None:
    """统一坐标轴样式：去顶右边框、淡 y 网格、刻度朝外。"""
    ax.grid(axis="y", alpha=0.12)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(direction="out")


def _time_ticks(ax, dates: List[datetime.datetime], n: int = 9,
                fmt: str = "%m/%d %H:%M") -> None:
    """等距抽 n 个时刻作 x 刻度（同 MATLAB tickRows 做法）。"""
    if not dates:
        return
    idx = np.unique(np.round(np.linspace(0, len(dates) - 1, min(n, len(dates)))).astype(int))
    ax.set_xticks(idx)
    ax.set_xticklabels([dates[i].strftime(fmt) for i in idx])


def _day_ticks(ax, dates: List[datetime.datetime], x: np.ndarray) -> None:
    """x 刻度对齐自然日零点（同 MATLAB storage_day_ticks，超过 14 个日出头稀疏显示）。"""
    idx = [0] + [i for i in range(1, len(dates)) if dates[i].hour == 0]
    if len(idx) > 14:
        keep = set(np.round(np.linspace(0, len(idx) - 1, 14)).astype(int))
        idx = [i for j, i in enumerate(idx) if j in keep]
    ax.set_xticks(x[idx])
    ax.set_xticklabels([dates[i].strftime("%m/%d") for i in idx])
    ax.grid(axis="x", alpha=0.15)
    ax.set_xlabel("日期（月/日）")


def _short_labels(names: List[str]) -> List[str]:
    """机组名缩短为图用短名（同 hainan_plot_labels.m：保留 # 序号、去空格下划线、截 12 字、重名加·序号）。"""
    labels = []
    for name in names:
        num = name.split("#")[-1].strip() if "#" in name else ""
        base = (name.split("#")[0] if num else name).replace(" ", "").replace("_", "")
        label = base + (f" #{num}" if num else "")
        if len(label) > 12:
            label = label[:11] + "…"
        labels.append(label)
    seen: Dict[str, int] = {}
    for i, label in enumerate(labels):
        seen[label] = seen.get(label, 0) + 1
        if seen[label] > 1:
            labels[i] = f"{label}·{seen[label]}"
    return labels


def _daily_index(dates: List[datetime.datetime]) -> np.ndarray:
    """把逐时日期映射为自然日序号（0 起）。"""
    return np.array([(d - dates[0]).days for d in dates])


# ─────────────────────────────────────────────────────────────────────────────
# 结果图绘制器
# ─────────────────────────────────────────────────────────────────────────────

# 抽蓄逐台运行状态四色：停机 / 抽水 / 发电 / 检修（同 plot_hainan_results.m L432）
_PS_STATE_COLORS = ListedColormap([(0.93, 0.93, 0.93), (0.25, 0.70, 0.65),
                                   (0.18, 0.49, 0.70), (0.80, 0.80, 0.50)])
# 火电逐台出力热图渐变：零出力近白 → 满出力深蓝（同 MATLAB thermalMap 四停点插值）
_THERMAL_MAP = LinearSegmentedColormap.from_list(
    "thermal", [(0.00, (0.96, 0.97, 0.98)), (0.25, (0.64, 0.82, 0.87)),
                (0.55, (0.19, 0.57, 0.70)), (1.00, (0.06, 0.24, 0.40))])
# 备用分解来源配色（煤电/气电/水电/抽蓄/电池/氢/压空，同 MATLAB reserveColors）
_RESERVE_COLORS = [(0.35, 0.40, 0.46), (0.75, 0.48, 0.30), (0.18, 0.61, 0.66),
                   (0.25, 0.43, 0.72), (0.54, 0.65, 0.36), (0.58, 0.40, 0.72),
                   (0.85, 0.61, 0.22)]
# 水电逐站堆叠配色（同 plot_hainan_hydro colors，循环取用）
_HYDRO_COLORS = [(0.13, 0.39, 0.59), (0.25, 0.62, 0.67), (0.40, 0.68, 0.49),
                 (0.88, 0.64, 0.27), (0.57, 0.48, 0.68)]
# 检修安排五类配色：煤电/气电/核电/生物质/抽蓄（同 MATLAB maintenanceTypeColor）
_MAINT_COLORS = [(0.78, 0.30, 0.22), (0.20, 0.52, 0.72), (0.55, 0.40, 0.72),
                 (0.38, 0.64, 0.34), (0.90, 0.62, 0.16)]
# 设备出力统计 14 行配色（同 MATLAB devicePieColors）
_DEVICE_COLORS = [(0.36, 0.40, 0.46), (0.75, 0.49, 0.32), (0.50, 0.62, 0.32),
                  (0.65, 0.51, 0.72), (0.14, 0.48, 0.72), (0.30, 0.66, 0.51),
                  (0.12, 0.48, 0.39), (0.95, 0.73, 0.25), (0.89, 0.45, 0.23),
                  (0.76, 0.38, 0.55), (0.27, 0.42, 0.70), (0.38, 0.69, 0.70),
                  (0.62, 0.32, 0.65), (0.55, 0.62, 0.25)]
# 度电成本四段配色：年化投资/固定运维/燃料及变动/排放（同 MATLAB lcoeColors）
_LCOE_COLORS = [(0.16, 0.43, 0.65), (0.30, 0.65, 0.52), (0.89, 0.55, 0.25),
                (0.55, 0.57, 0.61)]
# 成本构成六联面板配色（同 MATLAB costPanelColors）
_COST_PANEL_COLORS = [(0.16, 0.43, 0.65), (0.75, 0.49, 0.32), (0.25, 0.60, 0.50),
                      (0.56, 0.45, 0.67), (0.30, 0.57, 0.73), (0.68, 0.47, 0.48)]
# 成本核算的 14 类设备（行序同 MATLAB UnitLCOESummary / _device_stats_rows），末四类为储能
_COST_TYPES = ["煤电", "气电", "生物质", "核电", "常规水电", "陆上风电", "海上风电",
               "普通光伏", "光热", "新能源友好站", "抽水蓄能", "独立电化学储能",
               "氢储能", "压缩空气储能"]
_COST_STORAGE_MASK = [t in ("抽水蓄能", "独立电化学储能", "氢储能", "压缩空气储能")
                      for t in _COST_TYPES]


class ResultsPlotter:
    """解 CSV + 原始 JSON 的结果图绘制器（一图一方法，plot_all 依序全画）。"""

    def __init__(self, solution: Dict[str, Any], data: Dict[str, Any], T: int) -> None:
        """保存解字典、原始数据与时域长度，预生成逐时日期轴。

        Args:
            solution (Dict[str, Any]): load_solution_csv 的返回值。
            data (Dict[str, Any]): DataLoader.load() 的原始数据（全年长度）。
            T (int): 解 CSV 对应的时域小时数。
        """
        self.sol = solution
        self.data = data
        self.T = T
        self.dt = data["system"]["timestep_h"]
        start = datetime.datetime(data["system"]["year"], 1, 1)
        self.dates = [start + datetime.timedelta(hours=t * self.dt) for t in range(T)]

    # ── 取数工具 ──

    def _g(self, name: str) -> dict:
        """取变量组取值字典；组不存在（模块未建/无设备）返回空字典，物理上即 0。"""
        group = self.sol.get(name)
        return group if isinstance(group, dict) else {}

    def _units(self, seg: str) -> List[dict]:
        """汇总各分区某段的设备/场站/电站列表。"""
        return [u for z in self.data.get("zones", []) for u in z.get(seg, {}).get("units", [])]

    def _farms(self, res: str) -> List[dict]:
        """汇总各分区风/光场站列表。"""
        return [f for z in self.data.get("zones", []) for f in z.get(res, {}).get("farms", [])]

    def _stations(self) -> List[dict]:
        """汇总各分区新能源一体化电站列表。"""
        return [s for z in self.data.get("zones", [])
                for s in z.get("re_integrated", {}).get("stations", [])]

    def _uids(self, seg: str) -> List[str]:
        """某段设备的 uid 列表。"""
        return [u["uid"] for u in self._units(seg)]

    def _wind_uids(self, kind: str) -> List[str]:
        """风电场站按陆/海拆分（场站 uid 含「海风」判海风，其余陆风）。"""
        return [f["uid"] for f in self._farms("wind")
                if ("海风" in f["uid"]) == (kind == "off")]

    def _row(self, name: str, uid: str) -> np.ndarray:
        """取某设备在变量组中的逐时序列 (T,)。"""
        group = self._g(name)
        return np.array([group.get((uid, t), 0.0) for t in range(self.T)])

    def _sum(self, name: str, uids: Optional[List[str]]) -> np.ndarray:
        """变量组按设备清单过滤后逐时求和，返回 (T,)；uids 为 None 时不过滤。"""
        series = np.zeros(self.T)
        for (uid, t), v in self._g(name).items():
            if t < self.T and (uids is None or uid in uids):
                series[t] += v
        return series

    def _load_series(self, actual: bool) -> np.ndarray:
        """逐时负荷：actual=True 取 actual_load 变量组（响应后），False 取原始 p_load 曲线求和。"""
        if actual:
            return self._sum("actual_load", None)
        series = np.zeros(self.T)
        for zone in self.data.get("zones", []):
            series += np.asarray(zone["load"]["timeseries"]["p_load_wan_kw_t"][: self.T])
        return series

    def _boundaries(self, group: str, initial_group: Optional[str], uid: str) -> np.ndarray:
        """取 T+1 个库存边界序列：期初变量 + 逐时段末变量组。

        E_bat 类变量组自带期初键 (uid, 0..T)，initial_group 传 None。
        """
        if initial_group is None:
            return np.array([self._g(group).get((uid, k), np.nan) for k in range(self.T + 1)])
        head = self._g(initial_group).get((uid,), np.nan)
        tail = [self._g(group).get((uid, t), np.nan) for t in range(self.T)]
        return np.concatenate([[head], tail])

    def _net_flow(self, var: str, channels: List[dict]) -> np.ndarray:
        """通道功率汇总为本区域净受入（to 端为正、from 端为负）。"""
        series = np.zeros(self.T)
        zone_ids = {z["zone_id"] for z in self.data.get("zones", [])}
        for ch in channels:
            for t in range(self.T):
                f = self._g(var).get((ch["name"], t), 0.0)
                if ch.get("to_zone") in zone_ids:
                    series[t] += f
                if ch.get("from_zone") in zone_ids:
                    series[t] -= f
        return series

    # ── 00 设备运行堆叠 ──

    def _device_columns(self) -> List[Tuple[str, np.ndarray, tuple]]:
        """组装设备运行堆叠的 (名称, T 长序列, 颜色) 列表，顺序与配色同 MATLAB plotStackOrder。"""
        # 1. 设备清单（水电按径流/库容拆列，风电按陆/海拆列）
        coal, gas, bio = self._uids("coal"), self._uids("gas"), self._uids("biomass")
        nuc, csp = self._uids("nuclear"), self._uids("csp")
        hydro_ror = [u["uid"] for u in self._units("hydro") if u["type"] == "ror"]
        hydro_res = [u["uid"] for u in self._units("hydro") if u["type"] == "res"]
        on, off = self._wind_uids("on"), self._wind_uids("off")
        pv = [f["uid"] for f in self._farms("pv")]
        fr = [s["uid"] for s in self._stations()]
        ps, bat = self._uids("pumped_hydro"), self._uids("battery")
        h2, caes = self._uids("hydrogen"), self._uids("caes")
        inter = self.data.get("inter_zonal", {})
        schedule = np.zeros(self.T)
        zone_ids = {z["zone_id"] for z in self.data.get("zones", [])}
        for sch in inter.get("inter_provincial_schedule", {}).get("schedules", []):
            if sch.get("from_zone") in zone_ids or sch.get("to_zone") in zone_ids:
                schedule += np.asarray(sch["power_wan_kw_t"][: self.T])  # 正=受入

        # 2. 列序同 MATLAB：基础供电→风光→负荷跟随→高峰调节→充电负半轴→交换与失负荷
        return [
            ("核电", self._sum("P_nuc", nuc), (0.65, 0.51, 0.72)),
            ("生物质", self._sum("P_bio", bio), (0.50, 0.62, 0.32)),
            ("径流式水电", self._sum("P_hydro", hydro_ror), (0.36, 0.72, 0.86)),
            ("陆上风电", self._sum("P_wind_act", on), (0.30, 0.66, 0.51)),
            ("海上风电", self._sum("P_wind_act", off), (0.12, 0.48, 0.39)),
            ("光伏", self._sum("P_pv_act", pv), (0.95, 0.73, 0.25)),
            ("友好一体化电站", self._sum("P_fr_out", fr), (0.76, 0.38, 0.55)),
            ("煤电", self._sum("P_coal", coal), (0.36, 0.40, 0.46)),
            ("气电", self._sum("P_gas", gas), (0.75, 0.49, 0.32)),
            ("库容式水电", self._sum("P_hydro", hydro_res), (0.14, 0.48, 0.72)),
            ("光热", self._sum("P_csp", csp), (0.89, 0.45, 0.23)),
            ("抽水蓄能发电", self._sum("P_ps_g", ps), (0.27, 0.42, 0.70)),
            ("独立电化学储能放电", self._sum("P_bat_d", bat), (0.38, 0.69, 0.70)),
            ("氢储能发电", self._sum("P_h2_fc", h2), (0.62, 0.32, 0.65)),
            ("压缩空气储能放电", self._sum("P_caes_d", caes), (0.55, 0.62, 0.25)),
            ("抽水蓄能抽水", -self._sum("P_ps_p", ps), (0.27, 0.42, 0.70)),
            ("独立电化学储能充电", -self._sum("P_bat_c", bat), (0.38, 0.69, 0.70)),
            ("氢储能制氢耗电", -self._sum("P_h2_el", h2), (0.62, 0.32, 0.65)),
            ("压缩空气储能充电", -self._sum("P_caes_c", caes), (0.55, 0.62, 0.25)),
            ("省内净交换", self._net_flow("P_line", inter.get("lines", [])), (0.66, 0.70, 0.76)),
            ("省间互济", self._net_flow("F_inter", inter.get("inter_provincial_channels", [])),
             (0.49, 0.47, 0.65)),
            ("既定跨区输电", schedule, (0.71, 0.63, 0.48)),
            ("未供电负荷", self._sum("P_shed", None), (0.85, 0.26, 0.30)),
        ]

    def plot_operation(self, out_dir: str) -> str:
        """画 00_设备堆叠_1：上=逐小时正负堆叠柱+响应后/原始负荷线，下=逐日平均。"""
        # 1. 组装列并滤掉全零列，取双负荷线
        cols = [(n, s, c) for n, s, c in self._device_columns() if np.abs(s).max() > 1e-6]
        actual, original = self._load_series(True), self._load_series(False)
        x = np.arange(self.T)

        # 2. 上图：正负值分别堆叠（同 MATLAB stacked 柱在零线上下各自堆叠）
        fig, (ax, ax_day) = plt.subplots(2, 1, figsize=(15.5, 10.5))
        bottom_pos, bottom_neg = np.zeros(self.T), np.zeros(self.T)
        for name, series, color in cols:
            pos, neg = np.where(series > 0, series, 0.0), np.where(series < 0, series, 0.0)
            ax.bar(x, pos, width=0.96, bottom=bottom_pos, color=color, label=name)
            if neg.any():
                ax.bar(x, neg, width=0.96, bottom=bottom_neg, color=color)
            bottom_pos, bottom_neg = bottom_pos + pos, bottom_neg + neg
        ax.plot(x, actual, color="#212630", lw=1.8, label="响应后负荷")
        if np.abs(original - actual).max() > 1e-6:
            ax.plot(x, original, "--", color="#767a7d", lw=1.3, label="原始负荷")
        ax.axhline(0, color="#404448", lw=0.8)
        _time_ticks(ax, self.dates)
        ax.set_xlim(0.4, self.T + 0.6)
        ax.set_ylabel("功率 / 万千瓦")
        ax.set_xlabel("时间（月/日 时:分）")
        ax.set_title(f"海南全省设备运行｜{self.dates[0]:%Y-%m-%d %H:%M} 起 {self.T} 小时",
                     fontsize=14)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.10), ncol=6,
                  fontsize=9, frameon=False)
        _style(ax)

        # 3. 下图：全周期逐日平均（首末不足一日按实际小时数平均，电量口径与逐时一致）
        day_index = _daily_index(self.dates)
        n_days = int(day_index[-1]) + 1
        hours = np.bincount(day_index, minlength=n_days).astype(float)
        day_x = np.arange(n_days)
        bottom_pos, bottom_neg = np.zeros(n_days), np.zeros(n_days)
        for name, series, color in cols:
            daily = np.bincount(day_index, weights=series, minlength=n_days) / hours
            pos, neg = np.where(daily > 0, daily, 0.0), np.where(daily < 0, daily, 0.0)
            ax_day.bar(day_x, pos, width=1.0, bottom=bottom_pos, color=color)
            if neg.any():
                ax_day.bar(day_x, neg, width=1.0, bottom=bottom_neg, color=color)
            bottom_pos, bottom_neg = bottom_pos + pos, bottom_neg + neg
        ax_day.plot(day_x, np.bincount(day_index, weights=actual) / hours,
                    color="#212630", lw=1.6)
        ax_day.plot(day_x, np.bincount(day_index, weights=original) / hours,
                    "--", color="#767a7d", lw=1.1)
        ax_day.axhline(0, color="#404448", lw=0.8)
        day_dates = [self.dates[0] + datetime.timedelta(days=d) for d in range(n_days)]
        _time_ticks(ax_day, day_dates, n=12, fmt="%m/%d")
        ax_day.set_xlim(0.4, n_days + 0.6)
        ax_day.set_ylabel("日平均功率 / 万千瓦")
        ax_day.set_title(f"全周期逐日平均功率｜{self.T}小时，{n_days}个自然日")
        _style(ax_day)
        fig.tight_layout()
        return _save(fig, out_dir, "00_设备堆叠_1")

    # ── 02 火电出力 ──

    def plot_thermal(self, out_dir: str) -> Optional[str]:
        """画 02_火电出力：上=煤/气/生物质分类合计堆叠+火电合计线，下=各类逐台实际出力热图。"""
        # 1. 三类机组（零装机记录不绘制，如 p_nom=0 的气电规划机组）
        blocks = [("煤电", "P_coal", self._units("coal")),
                  ("气电", "P_gas", self._units("gas")),
                  ("生物质", "P_bio", self._units("biomass"))]
        shown = {kind: [u for u in units if u["p_nom_wan_kw"] > 0]
                 for kind, _, units in blocks}
        n_shown = sum(len(v) for v in shown.values())
        if n_shown == 0:
            return None

        # 2. 网格：顶部合计行 + 各类逐台热图行（行高随机组数）
        spans = [max(2, len(shown[kind])) if shown[kind] else 0 for kind, _, _ in blocks]
        top_span = max(4, round(0.2 * sum(spans)))
        fig = plt.figure(figsize=(15.5, max(11.0, 0.25 * n_shown + 4.3)))
        gs = fig.add_gridspec(top_span + sum(spans), 1)
        type_colors = [(0.36, 0.40, 0.46), (0.75, 0.49, 0.32), (0.50, 0.62, 0.32)]
        x = np.arange(self.T)

        # 3. 顶部：分类合计堆叠柱 + 火电合计线
        ax_top = fig.add_subplot(gs[:top_span, 0])
        bottom = np.zeros(self.T)
        for (kind, var, _), color in zip(blocks, type_colors):
            series = self._sum(var, [u["uid"] for u in shown[kind]])
            ax_top.bar(x, series, width=1.0, bottom=bottom, color=color, label=kind)
            bottom += series
        ax_top.plot(x, bottom, color="#26303c", lw=1.2, label="火电合计")
        _day_ticks(ax_top, self.dates, x)
        ax_top.set_xlim(0.5, self.T + 0.5)
        ax_top.set_ylabel("发电功率 / 万千瓦")
        ax_top.set_title("各类火电实际出力")
        ax_top.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=4,
                      fontsize=9, frameon=False)
        _style(ax_top)

        # 4. 各类逐台出力热图（浅色为零出力，深色为较高出力；色标按类各自定标，同 MATLAB）
        row0 = top_span
        for (kind, var, _), span in zip(blocks, spans):
            if not span:
                continue
            units = shown[kind]
            power = np.array([self._row(var, u["uid"]) for u in units])
            power_max = max(1.0, float(power.max()) if power.size else 0.0)
            ax_hm = fig.add_subplot(gs[row0:row0 + span, 0])
            im = ax_hm.imshow(power, aspect="auto", interpolation="nearest",
                              vmin=0.0, vmax=power_max, cmap=_THERMAL_MAP)
            ax_hm.set_yticks(range(len(units)))
            ax_hm.set_yticklabels(_short_labels([u["uid"] for u in units]), fontsize=9)
            _day_ticks(ax_hm, self.dates, x)
            ax_hm.set_xlim(0.5, self.T + 0.5)
            ax_hm.set_title(f"{kind}逐台机组实际出力｜浅色为零出力，深色为较高出力")
            fig.colorbar(im, ax=ax_hm, shrink=0.8, label="实际出力 / 万千瓦")
            row0 += span
        fig.suptitle(f"海南火电出力｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                     f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "02_火电出力")

    # ── 03/04/15/16 储能运行 ──

    def _storage_panels(self, ax_p, ax_s, discharge: np.ndarray, charge: np.ndarray,
                        soc: List[np.ndarray], rated: List[float], lo: List[float],
                        hi: List[float], names: List[str],
                        power_legend: Tuple[str, str]) -> None:
        """画储能一类的一对联图：上=充放电功率（充电负半轴），下=逐台 SOC 折线与上下限虚线。"""
        # 1. 功率柱：放电为正、充电为负
        x = np.arange(self.T)
        ax_p.bar(x, discharge, width=0.9, color=(0.18, 0.49, 0.70), label=power_legend[0])
        ax_p.bar(x, -charge, width=0.9, color=(0.25, 0.70, 0.65), label=power_legend[1])
        ax_p.axhline(0, color="#666666", lw=0.8)
        _day_ticks(ax_p, self.dates, x)
        ax_p.set_xlim(0.5, self.T + 0.5)
        ax_p.set_ylabel("功率 / 万千瓦")
        ax_p.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2,
                    fontsize=9, frameon=False)
        _style(ax_p)

        # 2. SOC：T+1 个边界点折线 + 各台上下限虚线
        bx = np.arange(self.T + 1)
        for i, (s, r, l, h) in enumerate(zip(soc, rated, lo, hi)):
            color = f"C{i % 10}"
            ax_s.plot(bx, 100.0 * s / r, color=color, lw=1.7, label=names[i])
            ax_s.axhline(100.0 * l, ls="--", color=color, lw=1.0)
            ax_s.axhline(100.0 * h, ls="--", color=color, lw=1.0)
        ax_s.set_xlim(0, self.T)
        ax_s.set_ylim(0, 100)
        ax_s.set_ylabel("SOC / %")
        boundary_dates = self.dates + [self.dates[-1] + datetime.timedelta(hours=self.dt)]
        _day_ticks(ax_s, boundary_dates, bx)
        ax_s.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0),
                    ncol=min(6, max(1, len(names))), fontsize=9, frameon=False)
        _style(ax_s)

    def plot_pumped_hydro(self, out_dir: str) -> Optional[str]:
        """画 03_抽水蓄能：逐台出力（发电正/抽水负）、逐台运行状态条、逐台 SOC。"""
        ps = self._units("pumped_hydro")
        if not ps:
            return None
        # 1. 逐台功率与状态（抽水>0→抽水、发电>0→发电，外生检修覆盖为第 4 态）
        n_ps = len(ps)
        names = _short_labels([u["uid"] for u in ps])
        colors = [f"C{i % 10}" for i in range(n_ps)]
        gen = np.array([self._row("P_ps_g", u["uid"]) for u in ps])
        pump = np.array([self._row("P_ps_p", u["uid"]) for u in ps])
        state = np.zeros((n_ps, self.T))
        state[pump > 0] = 1
        state[gen > 0] = 2
        for i, u in enumerate(ps):
            maint = np.asarray(u["timeseries"]["maintenance_t"][: self.T])
            state[i, maint > 0.5] = 3
        conflict = int((np.any(gen > 0, axis=0) & np.any(pump > 0, axis=0)).sum())
        x = np.arange(self.T)

        # 2. 三联图
        fig, (ax_p, ax_s, ax_e) = plt.subplots(
            3, 1, figsize=(14.5, 10.5),
            gridspec_kw={"height_ratios": [2, 1, 2]})
        bottom_pos, bottom_neg = np.zeros(self.T), np.zeros(self.T)
        for i in range(n_ps):
            ax_p.bar(x, gen[i], width=0.9, bottom=bottom_pos, color=colors[i],
                     label=names[i])
            ax_p.bar(x, -pump[i], width=0.9, bottom=bottom_neg, color=colors[i])
            bottom_pos += gen[i]
            bottom_neg -= pump[i]
        ax_p.axhline(0, color="#666666", lw=0.8)
        _day_ticks(ax_p, self.dates, x)
        ax_p.set_xlim(0.5, self.T + 0.5)
        ax_p.set_ylabel("功率 / 万千瓦")
        ax_p.set_title("逐台抽蓄出力（正为发电，负为抽水）")
        ax_p.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=6,
                    fontsize=9, frameon=False)
        _style(ax_p)
        ax_s.imshow(state + 1, aspect="auto", interpolation="nearest",
                    vmin=0.5, vmax=4.5, cmap=_PS_STATE_COLORS)
        ax_s.set_yticks(range(n_ps))
        ax_s.set_yticklabels(names, fontsize=9)
        _day_ticks(ax_s, self.dates, x)
        ax_s.set_xlim(0.5, self.T + 0.5)
        for i in range(n_ps - 1):
            ax_s.axhline(i + 0.5, color="w", lw=1.0)
        handles = [Patch(color=c, label=l) for c, l in zip(
            _PS_STATE_COLORS.colors, ["停机", "抽水", "发电", "检修"])]
        ax_s.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0),
                    ncol=4, fontsize=9, frameon=False)
        ax_s.set_title(f"逐台运行状态｜同一分区内抽发方向冲突小时数：{conflict}")
        soc = [self._boundaries("E_ps", "E_ps_initial", u["uid"]) for u in ps]
        bx = np.arange(self.T + 1)
        for i, s in enumerate(soc):
            ax_e.plot(bx, 100.0 * s / ps[i]["energy_wan_kwh"], color=colors[i],
                      lw=1.7, label=names[i])
        ax_e.axhline(100.0 * ps[0]["static"]["soc_min"], ls="--", color="#666666", lw=1.0)
        ax_e.axhline(100.0 * ps[0]["static"]["soc_max"], ls="--", color="#666666", lw=1.0)
        ax_e.set_xlim(0, self.T)
        ax_e.set_ylim(0, 100)
        ax_e.set_ylabel("SOC / %")
        boundary_dates = self.dates + [self.dates[-1] + datetime.timedelta(hours=self.dt)]
        _day_ticks(ax_e, boundary_dates, bx)
        ax_e.set_title("逐台SOC（等效水库能量比例，虚线为上下限）")
        ax_e.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=6,
                    fontsize=9, frameon=False)
        _style(ax_e)
        fig.suptitle("海南抽水蓄能运行分析｜逐小时数据，按日节点", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "03_抽水蓄能")

    def plot_storage(self, out_dir: str) -> List[str]:
        """画独立储能三图：04_独立储能、15_氢储能、16_压缩空气储能（友好站储能见 19）。"""
        saved: List[str] = []

        # 1. 独立电化学储能（04，legend 放电/充电）
        bat = self._units("battery")
        if bat:
            fig, axes = plt.subplots(2, 1, figsize=(14.5, 8.0))
            self._storage_panels(
                axes[0], axes[1],
                self._sum("P_bat_d", None), self._sum("P_bat_c", None),
                [self._boundaries("E_bat", None, u["uid"]) for u in bat],
                [u["energy_wan_kwh"] for u in bat],
                [u["static"]["soc_min"] for u in bat], [u["static"]["soc_max"] for u in bat],
                _short_labels([u["uid"] for u in bat]), ("放电", "充电"))
            axes[0].set_title("独立电化学储能充放电功率")
            axes[1].set_title("独立电化学储能 SOC（虚线为上下限）")
            fig.suptitle("独立电化学储能运行｜逐小时数据，按日节点", fontsize=13)
            fig.tight_layout()
            saved.append(_save(fig, out_dir, "04_独立储能"))

        # 2. 氢储能（15，SOC 按储氢质量比例）
        h2 = self._units("hydrogen")
        if h2:
            fig, axes = plt.subplots(2, 1, figsize=(14.5, 8.0))
            self._storage_panels(
                axes[0], axes[1],
                self._sum("P_h2_fc", None), self._sum("P_h2_el", None),
                [self._boundaries("H2_tank", "H2_initial", u["uid"]) for u in h2],
                [u["static"]["tank_capacity_kg"] for u in h2],
                [u["static"]["tank_sot_min"] for u in h2],
                [u["static"]["tank_sot_max"] for u in h2],
                _short_labels([u["uid"] for u in h2]), ("燃料电池发电", "电解槽制氢耗电"))
            axes[0].set_title("氢储能充放电功率")
            axes[1].set_title("氢储能 SOC（虚线为上下限；按储氢质量比例）")
            fig.suptitle("氢储能运行｜SOC按储氢质量比例，逐小时数据、按日节点", fontsize=13)
            fig.tight_layout()
            saved.append(_save(fig, out_dir, "15_氢储能"))

        # 3. 压缩空气储能（16，SOC 按等效能量比例）
        caes = self._units("caes")
        if caes:
            fig, axes = plt.subplots(2, 1, figsize=(14.5, 8.0))
            self._storage_panels(
                axes[0], axes[1],
                self._sum("P_caes_d", None), self._sum("P_caes_c", None),
                [self._boundaries("E_caes", "E_caes_initial", u["uid"]) for u in caes],
                [u["energy_wan_kwh"] for u in caes],
                [u["static"]["soc_min"] for u in caes], [u["static"]["soc_max"] for u in caes],
                _short_labels([u["uid"] for u in caes]), ("膨胀发电", "压缩耗电"))
            axes[0].set_title("压缩空气储能充放电功率")
            axes[1].set_title("压缩空气储能 SOC（虚线为上下限；等效能量比例）")
            fig.suptitle("压缩空气储能运行｜SOC按等效能量比例，逐小时数据、按日节点",
                         fontsize=13)
            fig.tight_layout()
            saved.append(_save(fig, out_dir, "16_压缩空气储能"))
        return saved

    # ── 06 设备出力统计 ──

    def _device_stats_rows(self) -> Tuple[List[str], List[float], List[float]]:
        """十四行设备的 (名称, 全周期电量, 装机容量)，行序与装机口径同 MATLAB deviceNames。"""
        on, off = self._wind_uids("on"), self._wind_uids("off")
        names = ["煤电", "气电", "生物质", "核电", "常规水电", "陆上风电", "海上风电",
                 "普通光伏", "光热", "新能源友好站净上网", "抽蓄发电", "独立储能放电",
                 "氢储能发电", "压缩空气储能放电"]
        energy = [self._sum(var, None).sum() * self.dt for var in
                  ("P_coal", "P_gas", "P_bio", "P_nuc", "P_hydro")]
        energy += [self._sum("P_wind_act", on).sum() * self.dt,
                   self._sum("P_wind_act", off).sum() * self.dt,
                   self._sum("P_pv_act", None).sum() * self.dt,
                   self._sum("P_csp", None).sum() * self.dt,
                   self._sum("P_fr_out", None).sum() * self.dt,
                   self._sum("P_ps_g", None).sum() * self.dt,
                   self._sum("P_bat_d", None).sum() * self.dt,
                   self._sum("P_h2_fc", None).sum() * self.dt,
                   self._sum("P_caes_d", None).sum() * self.dt]

        def cap(seg: str, key: str = "p_nom_wan_kw") -> float:
            return sum(u[key] for u in self._units(seg))

        # 氢储能装机在 static.fuelcell_power_wan_kw（顶层无该键）
        capacity = [cap("coal"), cap("gas"), cap("biomass"), cap("nuclear"),
                    cap("hydro"),
                    sum(f["p_nom_wan_kw"] for f in self._farms("wind")
                        if "海风" not in f["uid"]),
                    sum(f["p_nom_wan_kw"] for f in self._farms("wind")
                        if "海风" in f["uid"]),
                    sum(f["p_nom_wan_kw"] for f in self._farms("pv")),
                    cap("csp"),
                    sum(s["wind"]["p_nom_wan_kw"] + s["pv"]["p_nom_wan_kw"]
                        for s in self._stations()),
                    cap("pumped_hydro"), cap("battery", "power_wan_kw"),
                    sum(u["static"]["fuelcell_power_wan_kw"]
                        for u in self._units("hydrogen")),
                    cap("caes", "power_wan_kw")]
        return names, energy, capacity

    def plot_device_stats(self, out_dir: str) -> str:
        """画 06_设备出力统计：电量占比饼图（图例带百分比）+ 利用小时/利用率柱图。"""
        names, energy, capacity = self._device_stats_rows()

        # 1. 左：电量占比饼图，图例条目「名称 xx.x%」（14 行明细口径）
        fig, (ax_e, ax_h, ax_r) = plt.subplots(1, 3, figsize=(17.5, 6.8))
        show = [i for i, v in enumerate(energy) if v > 0]
        if not show:
            ax_e.text(0.5, 0.5, "无数据", ha="center", va="center")
        else:
            total = sum(energy[i] for i in show)
            pct = [100.0 * energy[i] / total for i in show]
            labels = [f"{names[i]} {p:.1f}%" if p >= 3 else "" for i, p in zip(show, pct)]
            wedges, _ = ax_e.pie([energy[i] for i in show], labels=labels,
                                 colors=[_DEVICE_COLORS[i] for i in show],
                                 startangle=90, counterclock=False,
                                 wedgeprops={"edgecolor": "w"})
            ax_e.legend(wedges, [f"{names[i]} {p:.1f}%" for i, p in zip(show, pct)],
                        loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=2,
                        fontsize=7, frameon=False)
        ax_e.set_title("电量占比（发电/放电量）")

        # 2. 中/右：利用小时与利用率柱图，11 合并类目（火电=煤+气、风电=陆+海、
        #    新型储能=独立储能；友好站净上网不进柱图，同 MATLAB）
        groups = [("火电", (0, 1)), ("水电", (4,)), ("风电", (5, 6)), ("光伏", (7,)),
                  ("核电", (3,)), ("生物质", (2,)), ("抽水蓄能", (10,)),
                  ("新型储能", (11,)), ("光热", (8,)), ("氢储能", (12,)),
                  ("压缩空气", (13,))]
        hours = []
        for _, idx in groups:
            cap = sum(capacity[i] for i in idx)
            hours.append(sum(energy[i] for i in idx) / cap if cap > 0 else 0.0)
        rates = [h / self.T * 100.0 for h in hours]
        cats = [g for g, _ in groups]
        x = np.arange(len(cats))
        for ax, vals, color, title, ylab in (
                (ax_h, hours, (0.35, 0.55, 0.80), f"设备利用小时数 (h)（本次仿真{self.T}小时）", "小时 / h"),
                (ax_r, rates, (0.30, 0.65, 0.52), "设备利用率 (%)", "利用率 / %")):
            ax.bar(x, vals, color=color, width=0.62)
            for xi, v in zip(x, vals):
                if v > 0:
                    ax.text(xi, v, f"{v:.1f}", ha="center", va="bottom", fontsize=8)
            ax.set_xticks(x)
            ax.set_xticklabels(cats, rotation=45, ha="right", fontsize=9)
            ax.set_ylim(0, max(1.0, max(vals)) * 1.18)
            ax.set_ylabel(ylab)
            ax.set_title(title)
            _style(ax)
        fig.suptitle(f"海南设备出力统计｜全部{self.T}小时（储能放电单列；友好站计净上网量）",
                     fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "06_设备出力统计")

    # ── 07 新能源消纳 ──

    def _avail_series(self, res: str, farms: Optional[List[dict]] = None) -> np.ndarray:
        """可用功率曲线求和：风/光场站 + 友好电站站内同资源曲线。"""
        series = np.zeros(self.T)
        for farm in (self._farms(res) if farms is None else farms):
            series += np.asarray(farm["timeseries"]["available_t"][: self.T])
        for station in self._stations():
            series += np.asarray(station[res]["available_t"][: self.T])
        return series

    def plot_renewable(self, out_dir: str) -> Optional[str]:
        """画 07_新能源消纳汇总：装机与实际出力、逐时出力曲线、逐时消纳率、弃电原因构成。"""
        # 1. 三资源口径：风/光含友好站站内（可用-弃电=实际），光热为电站实际出力
        avail_w, avail_p = self._avail_series("wind"), self._avail_series("pv")
        curt_w = self._sum("P_wind_curt", None) + self._sum("P_fr_wind_curt", None)
        curt_p = self._sum("P_pv_curt", None) + self._sum("P_fr_pv_curt", None)
        act_w, act_p = avail_w - curt_w, avail_p - curt_p
        act_c = self._sum("P_csp", None)
        cap_w = (sum(f["p_nom_wan_kw"] for f in self._farms("wind"))
                 + sum(s["wind"]["p_nom_wan_kw"] for s in self._stations()))
        cap_p = (sum(f["p_nom_wan_kw"] for f in self._farms("pv"))
                 + sum(s["pv"]["p_nom_wan_kw"] for s in self._stations()))
        cap_c = sum(u["p_nom_wan_kw"] for u in self._units("csp"))
        if avail_w.sum() + avail_p.sum() + act_c.sum() <= 0:
            return None
        res = [("风电", cap_w, act_w, avail_w, curt_w, (0.30, 0.66, 0.51)),
               ("光伏", cap_p, act_p, avail_p, curt_p, (0.95, 0.73, 0.25)),
               ("光热", cap_c, act_c, None, None, (0.89, 0.45, 0.23))]

        # 2. 左上：装机容量与实际出力分组柱，x 类目标签第二行标利用小时
        fig, ((ax_cap, ax_curve), (ax_rate, ax_curt)) = plt.subplots(
            2, 2, figsize=(16.0, 10.0))
        x3 = np.arange(len(res))
        bw = 0.35
        ax_cap.bar(x3 - bw / 2, [c for _, c, _, _, _, _ in res], bw,
                   color="#5a6b7d", label="装机容量")
        ax_cap.bar(x3 + bw / 2, [a.mean() for _, _, a, _, _, _ in res], bw,
                   color="#2b927d", label="实际出力(平均)")
        for xi, (_, c, a, _, _, _) in zip(x3, res):
            ax_cap.text(xi - bw / 2, c, f"{c:.1f}", ha="center", va="bottom", fontsize=8)
            ax_cap.text(xi + bw / 2, a.mean(), f"{a.mean():.1f}",
                        ha="center", va="bottom", fontsize=8)
        ax_cap.set_xticks(x3)
        ax_cap.set_xticklabels(
            [f"{n}\n利用小时 {a.sum() * self.dt / c:.1f}" if c > 0 else n
             for n, c, a, _, _, _ in res], fontsize=9)
        ax_cap.set_ylim(0, max(c for _, c, _, _, _, _ in res) * 1.18)
        ax_cap.set_ylabel("功率 / 万千瓦")
        ax_cap.set_title("装机容量与实际出力")
        ax_cap.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2,
                      fontsize=9, frameon=False)
        _style(ax_cap)

        # 3. 右上：逐时出力曲线
        x = np.arange(self.T)
        for n, _, a, _, _, col in res:
            ax_curve.plot(x, a, color=col, lw=1.5, label=n)
        _day_ticks(ax_curve, self.dates, x)
        ax_curve.set_xlim(0.5, self.T + 0.5)
        ax_curve.set_ylabel("功率 / 万千瓦")
        ax_curve.set_title("逐时出力曲线")
        ax_curve.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3,
                        fontsize=9, frameon=False)
        _style(ax_curve)

        # 4. 左下：逐时消纳率（= 1 − 弃电/可用，可用为 0 的时刻断开）
        for n, _, _, av, cu, col in res:
            if av is None:
                continue
            rate = np.full(self.T, np.nan)
            mask = av > 0
            rate[mask] = 100.0 * (1.0 - cu[mask] / av[mask])
            ax_rate.plot(x, rate, color=col, lw=1.4, label=n)
        _day_ticks(ax_rate, self.dates, x)
        ax_rate.set_xlim(0.5, self.T + 0.5)
        ax_rate.set_ylabel("消纳率 / %")
        ax_rate.set_title("逐时消纳率")
        ax_rate.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2,
                       fontsize=9, frameon=False)
        _style(ax_rate)

        # 5. 右下：弃电原因构成（弃风/弃光电量与占可用比）
        rows = [("弃风", curt_w.sum() * self.dt, avail_w.sum()),
                ("弃光", curt_p.sum() * self.dt, avail_p.sum())]
        y2 = np.arange(len(rows))
        ax_curt.barh(y2, [e for _, e, _ in rows], height=0.5, color=(0.92, 0.57, 0.29))
        for yi, (_, e, av) in zip(y2, rows):
            share = 100.0 * e / av if av > 0 else 0.0
            ax_curt.text(e, yi, f" {e:.1f}（{share:.2f}%）", va="center", fontsize=9)
        ax_curt.set_yticks(y2)
        ax_curt.set_yticklabels([n for n, _, _ in rows])
        ax_curt.invert_yaxis()
        ax_curt.set_xlim(0, max(1.0, max(e for _, e, _ in rows)) * 1.35)
        ax_curt.set_xlabel("弃电量 / 万千瓦时")
        ax_curt.set_title("弃电原因构成")
        _style(ax_curt)

        fig.suptitle("海南新能源消纳汇总｜风/光含友好站站内，光热为电站实际出力", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "07_新能源消纳汇总")

    # ── 09 水电运行 ──

    def _hydro_hot_max(self) -> np.ndarray:
        """库容式水电最大可提供热备用：min(装机×可提供热备用, max(预想出力−实际出力, 0))。"""
        series = np.zeros(self.T)
        for u in self._units("hydro"):
            if u["type"] != "res":
                continue
            expected = np.asarray(u["timeseries"]["expected_output_wan_kw_t"][: self.T])
            headroom = np.maximum(expected - self._row("P_hydro", u["uid"]), 0.0)
            cap = u["p_nom_wan_kw"] if u["static"].get("can_provide_hot_reserve") else 0.0
            series += np.minimum(cap, headroom)
        return series

    def plot_hydro(self, out_dir: str) -> Optional[str]:
        """画 09_水电运行：上=逐站出力堆叠，下=总出力/实际备用/最大可提供备用/强迫/预想出力。"""
        units = self._units("hydro")
        if not units:
            return None

        # 1. 逐站出力与输入边界（强迫出力含径流+库容两式，预想出力全体机组）
        per_unit = [self._row("P_hydro", u["uid"]) for u in units]
        forced, expected = np.zeros(self.T), np.zeros(self.T)
        for u in units:
            expected += np.asarray(u["timeseries"]["expected_output_wan_kw_t"][: self.T])
            forced += np.asarray(u["timeseries"]["forced_output_wan_kw_t"][: self.T])

        # 2. 上下两联图
        fig, (ax_u, ax_t) = plt.subplots(2, 1, figsize=(14.5, 8.5))
        x = np.arange(self.T)
        bottom = np.zeros(self.T)
        names = _short_labels([u["uid"] for u in units])
        for i, series in enumerate(per_unit):
            color = _HYDRO_COLORS[i % len(_HYDRO_COLORS)]
            ax_u.bar(x, series, width=1.0, bottom=bottom, color=color, label=names[i])
            bottom += series
        _day_ticks(ax_u, self.dates, x)
        ax_u.set_xlim(0.5, self.T + 0.5)
        ax_u.set_ylabel("发电功率 / 万千瓦")
        ax_u.set_title("各水电站实际出力")
        ax_u.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=6,
                    fontsize=9, frameon=False)
        _style(ax_u)
        ax_t.plot(x, bottom, color="#1f5c8c", lw=1.8, label="水电实际总出力")
        ax_t.plot(x, self._sum("R_hydro", None), color="#d97a2e", lw=1.5, label="实际热备用")
        ax_t.plot(x, self._hydro_hot_max(), color="#c23847", lw=1.5, label="最大可提供热备用")
        ax_t.plot(x, forced, "--", color="#737a80", lw=1.3, label="强迫出力合计")
        ax_t.plot(x, expected, "--", color="#529e78", lw=1.3, label="预想出力合计")
        _day_ticks(ax_t, self.dates, x)
        ax_t.set_xlim(0.5, self.T + 0.5)
        ax_t.set_ylabel("功率 / 万千瓦")
        ax_t.set_title("总出力、实际备用与最大可提供备用（备用不计入实际发电）")
        ax_t.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=5,
                    fontsize=9, frameon=False)
        _style(ax_t)
        fig.suptitle(f"海南水电运行｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                     f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "09_水电运行")

    # ── 10 失负荷 ──

    def plot_shed(self, out_dir: str) -> str:
        """画 10_失负荷：逐时失负荷、分区电量、逐日电量；无失负荷时保留空图并标注。"""
        # 1. 分区逐时失负荷与日电量
        zone_ids = [z["zone_id"] for z in self.data.get("zones", [])]
        series = [np.array([self._g("P_shed").get((z, t), 0.0) for t in range(self.T)])
                  for z in zone_ids]
        total = sum(series)
        day_index = _daily_index(self.dates)
        n_days = int(day_index[-1]) + 1
        daily = np.bincount(day_index, weights=total, minlength=n_days) * self.dt

        # 2. 三联图：逐时（多分区堆叠）、分区电量 barh、逐日电量柱
        fig = plt.figure(figsize=(14.5, 8.5))
        gs = fig.add_gridspec(2, 2)
        ax_h = fig.add_subplot(gs[0, :])
        x = np.arange(self.T)
        bottom = np.zeros(self.T)
        for i, s in enumerate(series):
            color = f"C{i % 10}"
            ax_h.bar(x, s, width=0.96, bottom=bottom, color=color, label=zone_ids[i])
            bottom += s
        loss_hours = int((total > 1e-6).sum())
        ax_h.set_title(f"逐小时失负荷｜缺电 {loss_hours} h，最大缺口 {total.max():.2f} 万千瓦")
        _time_ticks(ax_h, self.dates)
        ax_h.set_xlim(0.5, self.T + 0.5)
        ax_h.set_ylabel("失负荷功率 / 万千瓦")
        ax_h.set_xlabel("时间（月/日 时:分）")
        if len(zone_ids) > 1:
            ax_h.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=6,
                        fontsize=9, frameon=False)
        if total.sum() <= 1e-6:
            ax_h.text(0.5, 0.5, "本次仿真无失负荷", transform=ax_h.transAxes,
                      ha="center", va="center", fontsize=14, color="#666b73")
        _style(ax_h)
        ax_z = fig.add_subplot(gs[1, 0])
        energy = [s.sum() * self.dt for s in series]
        ax_z.barh(np.arange(len(zone_ids)), energy, color=(0.85, 0.26, 0.30))
        ax_z.set_yticks(np.arange(len(zone_ids)))
        ax_z.set_yticklabels(zone_ids)
        ax_z.invert_yaxis()
        ax_z.set_xlabel("失负荷电量 / 万千瓦时")
        ax_z.set_title("各分区失负荷电量")
        _style(ax_z)
        ax_d = fig.add_subplot(gs[1, 1])
        day_x = np.arange(n_days)
        ax_d.bar(day_x, daily, width=0.8, color=(0.85, 0.26, 0.30))
        day_dates = [self.dates[0] + datetime.timedelta(days=d) for d in range(n_days)]
        _time_ticks(ax_d, day_dates, n=12, fmt="%m/%d")
        ax_d.set_xlim(0.5, n_days + 0.5)
        ax_d.set_ylabel("失负荷电量 / 万千瓦时")
        ax_d.set_xlabel("日期（月/日）")
        ax_d.set_title("逐日失负荷电量")
        _style(ax_d)
        fig.suptitle(f"海南失负荷分析｜全部{self.T}小时，合计 {total.sum() * self.dt:.3f} 万千瓦时"
                     "（失负荷为未供电松弛，不是需求响应削减）", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "10_失负荷")

    # ── 13 需求响应 ──

    def plot_dr(self, out_dir: str) -> Optional[str]:
        """画 13_需求响应：响应前后负荷、逐时响应功率（转入+转出+削减）、逐日响应电量。

        本模型未建转移负荷（待办⑨），转入/转出恒为 0，仅企业削减。
        """
        companies = [c for z in self.data.get("zones", [])
                     for c in z.get("demand_response", {}).get("companies", [])]
        if not companies:
            return None

        # 1. 响应功率与双负荷线（after 取 actual_load 解，= base − 转出 + 转入 − 削减）
        cut = self._sum("P_dr_cut", None)
        base, after = self._load_series(False), self._load_series(True)
        pin, pout = np.zeros(self.T), np.zeros(self.T)
        day_index = _daily_index(self.dates)
        n_days = int(day_index[-1]) + 1
        daily = np.array([np.bincount(day_index, weights=s, minlength=n_days) * self.dt
                          for s in (pout, pin, cut)])

        # 2. 三联图：负荷线、逐时响应堆叠（上增下减）、逐日响应电量分组柱
        blue, green, orange = (0.16, 0.39, 0.64), (0.14, 0.59, 0.48), (0.91, 0.48, 0.17)
        fig, (ax_l, ax_c, ax_d) = plt.subplots(3, 1, figsize=(15.0, 10.5))
        x = np.arange(self.T)
        ax_l.plot(x, base, color="#99a0a8", lw=1.0, label="原始负荷")
        ax_l.plot(x, after, color=blue, lw=1.1, label="需求响应后负荷（未扣失负荷）")
        ax_l.set_ylabel("负荷 / 万千瓦")
        ax_l.set_title(f"全周期负荷变化｜原始峰值 {base.max():.1f}，响应后峰值 {after.max():.1f} 万千瓦")
        ax_l.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2,
                    fontsize=9, frameon=False)
        _style(ax_l)
        ax_c.bar(x, pin, width=1.0, color=blue, label="转入：增加负荷")
        ax_c.bar(x, -pout, width=1.0, bottom=pin, color=green, label="转出：减少负荷")
        ax_c.bar(x, -cut, width=1.0, bottom=pin - pout, color=orange, label="削减：减少负荷")
        ax_c.axhline(0, color="#666666", lw=0.8)
        _day_ticks(ax_c, self.dates, x)
        ax_c.set_xlim(0.5, self.T + 0.5)
        ax_c.set_ylabel("负荷调整 / 万千瓦")
        ax_c.set_title("逐小时响应功率：上方增加用电，下方减少用电")
        ax_c.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3,
                    fontsize=9, frameon=False)
        _style(ax_c)
        day_x = np.arange(n_days)
        w = 0.8 / 3
        for k, (color, label) in enumerate(((green, "转出电量"), (blue, "转入电量"),
                                            (orange, "削减电量"))):
            ax_d.bar(day_x + (k - 1) * w, daily[k], width=w, color=color, label=label)
        day_dates = [self.dates[0] + datetime.timedelta(days=d) for d in range(n_days)]
        _time_ticks(ax_d, day_dates, n=12, fmt="%m/%d")
        ax_d.set_xlim(-0.6, n_days + 0.6)
        ax_d.set_ylabel("电量 / 万千瓦时")
        ax_d.set_xlabel("日期")
        ax_d.set_title(f"每日响应电量｜累计转出 {pout.sum() * self.dt:.1f}、"
                       f"转入 {pin.sum() * self.dt:.1f}、削减 {cut.sum() * self.dt:.1f} 万千瓦时")
        ax_d.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3,
                    fontsize=9, frameon=False)
        _style(ax_d)
        fig.suptitle(f"海南需求响应实际作用｜{self.T}小时（本模型未建转移负荷，转出/转入恒为 0）",
                     fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "13_需求响应实际作用")

    # ── 14 备用运行 ──

    def _reserve_max_series(self) -> Tuple[np.ndarray, np.ndarray]:
        """最大可提供备用（同 MATLAB reserveHotMaxByType 简化式：开停状态下的容量余量）。

        Returns:
            Tuple[np.ndarray, np.ndarray]: (热备用最大可提供, 冷备用最大可提供)，各 (T,)。
        """
        hot = np.zeros(self.T)
        # 煤电/气电：max(装机×u − 出力, 0)
        for seg, p_var, u_var in (("coal", "P_coal", "u_coal"), ("gas", "P_gas", "u_gas")):
            for u in self._units(seg):
                rated = u["p_nom_wan_kw"]
                hot += np.maximum(rated * np.round(self._row(u_var, u["uid"]))
                                  - self._row(p_var, u["uid"]), 0.0)
        hot += self._hydro_hot_max()
        for seg, p_var, u_var, key in (
                ("pumped_hydro", "P_ps_g", "u_ps_g", "p_nom_wan_kw"),
                ("battery", "P_bat_d", "u_bat_c", "power_wan_kw"),
                ("hydrogen", "P_h2_fc", "u_h2_fc", None),
                ("caes", "P_caes_d", "u_caes_d", "power_wan_kw")):
            units = self._units(seg)
            if not units:
                continue
            for u in units:
                rated = (u["static"]["fuelcell_power_wan_kw"] if key is None else u[key])
                # 电池为充电状态位（充电时不可放电）
                state = 1.0 - np.round(self._row(u_var, u["uid"])) if seg == "battery" \
                    else np.round(self._row(u_var, u["uid"]))
                hot += np.maximum(rated * state - self._row(p_var, u["uid"]), 0.0)
        cold = np.zeros(self.T)
        # 冷备用：装机×min(1−u, 1−m)（煤电检修为解、气电检修为外生曲线）
        for u in self._units("coal"):
            cold += u["p_nom_wan_kw"] * np.minimum(
                1 - np.round(self._row("u_coal", u["uid"])),
                1 - np.round(self._row("m_coal", u["uid"])))
        for u in self._units("gas"):
            maint = np.round(np.asarray(u["timeseries"]["maintenance_t"][: self.T]))
            cold += u["p_nom_wan_kw"] * np.minimum(
                1 - np.round(self._row("u_gas", u["uid"])), 1 - maint)
        return hot, cold

    def plot_reserve(self, out_dir: str) -> Optional[str]:
        """画 14_备用运行：热/冷备用逐时堆叠、需求虚线、最大可提供红线、备用不足曲线。"""
        # 1. 需求线与 system.py 同源（reserve_demands 自然周自算），短缺取解变量组
        reserve_zones = [z for z in self.data.get("zones", []) if "reserve_requirement" in z]
        if not reserve_zones:
            return None
        hot_req, cold_req = np.zeros(self.T), np.zeros(self.T)
        for area_zones in group_reserve_zones(reserve_zones).values():
            for t, hot, cold in reserve_demands(self.data["system"], area_zones):
                if t < self.T:
                    hot_req[t] += hot
                    cold_req[t] += cold
        hot_sources = (("煤电", "R_hot_coal"), ("气电", "R_hot_gas"), ("库容式水电", "R_hydro"),
                       ("抽水蓄能", "R_ps_hot"), ("独立电化学储能", "R_bat_hot"),
                       ("氢储能", "R_h2_hot"), ("压缩空气储能", "R_caes_hot"))
        cold_sources = (("煤电", "R_cold_coal"), ("气电", "R_cold_gas"))
        hot_max, cold_max = self._reserve_max_series()
        enforce = self.data["system"]["static"].get("enforce_system_reserve")
        status = "开启" if enforce else "关闭"

        # 2. 三联图：热备用堆叠+需求+红线、冷备用堆叠+需求+红线、不足曲线
        fig, axes = plt.subplots(3, 1, figsize=(15.5, 10.5))
        x = np.arange(self.T)
        for ax, sources, demand, max_line, lab in (
            (axes[0], hot_sources, hot_req, hot_max, "热备用"),
            (axes[1], cold_sources, cold_req, cold_max, "冷备用"),
        ):
            bottom = np.zeros(self.T)
            for i, (label, var) in enumerate(sources):
                series = self._sum(var, None)
                if series.max() <= 1e-6:
                    continue
                ax.bar(x, series, width=1.0, bottom=bottom, color=_RESERVE_COLORS[i],
                       label=label)
                bottom += series
            ax.plot(x, demand, "k--", lw=1.6, label=f"{lab}要求")
            ax.plot(x, max_line, color="#c23847", lw=1.6, label=f"最大可提供{lab}")
            _day_ticks(ax, self.dates, x)
            ax.set_xlim(0.5, self.T + 0.5)
            ax.set_ylabel(f"{lab} / 万千瓦")
            ax.set_title(f"实际{lab}（柱）与最大可提供{lab}（红线）｜强制约束{status}")
            ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=5,
                      fontsize=9, frameon=False)
            _style(ax)
        axes[2].plot(x, self._sum("R_hot_shortage", None), color="#336ead", lw=1.4,
                     label="热备用不足")
        axes[2].plot(x, self._sum("R_cold_shortage", None), color="#d97a2e", lw=1.4,
                     label="冷备用不足")
        axes[2].axhline(0, color="k", ls="--", lw=0.8)
        _day_ticks(axes[2], self.dates, x)
        axes[2].set_xlim(0.5, self.T + 0.5)
        axes[2].set_ylabel("备用不足 / 万千瓦")
        axes[2].set_title("计费不足量＝max（备用需求－已安排备用，0）")
        axes[2].legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2,
                       fontsize=9, frameon=False)
        _style(axes[2])
        fig.suptitle(f"海南备用运行｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                     f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "14_备用运行")

    # ── 17 检修安排 ──

    def plot_maintenance(self, out_dir: str) -> Optional[str]:
        """画 17_检修安排：五类机组检修状态条（煤电全部列出，其余仅列有检修者）+ 在检台数。"""
        # 1. 五类检修状态：煤电用 m_coal 解，气电/核电/生物质/抽蓄用外生 maintenance_t
        type_names = ["煤电", "气电", "核电", "生物质", "抽水蓄能"]
        rows = []  # (类型序号, uid, 状态序列)
        for i, u in enumerate(self._units("coal")):
            rows.append((0, u["uid"], np.round(self._row("m_coal", u["uid"]))))
        for type_idx, seg in ((1, "gas"), (2, "nuclear"), (3, "biomass"), (4, "pumped_hydro")):
            for u in self._units(seg):
                maint = np.round(np.asarray(u["timeseries"]["maintenance_t"][: self.T]))
                if maint.sum() > 0:
                    rows.append((type_idx, u["uid"], maint))
        if not rows:
            return None

        # 2. 上图：检修状态色条（底色 .95 浅灰，色块为检修），下图：逐时在检台数堆叠
        x = np.arange(self.T)
        fig, (ax_m, ax_c) = plt.subplots(
            2, 1, figsize=(15.5, 8.0),
            gridspec_kw={"height_ratios": [3, 1]})
        rgb = np.full((len(rows), self.T, 3), 0.95)
        for r, (type_idx, _, state) in enumerate(rows):
            on = state > 0.5
            rgb[r, on] = _MAINT_COLORS[type_idx]
        ax_m.imshow(rgb, aspect="auto", interpolation="nearest")
        ax_m.set_yticks(range(len(rows)))
        ax_m.set_yticklabels(_short_labels([uid for _, uid, _ in rows]), fontsize=9)
        _day_ticks(ax_m, self.dates, x)
        ax_m.set_xlim(0.5, self.T + 0.5)
        ax_m.set_ylim(len(rows) - 0.5, -0.5)
        for r in range(len(rows) - 1):
            ax_m.axhline(r + 0.5, color="w", lw=0.8)
        present = sorted({type_idx for type_idx, _, _ in rows})
        handles = [Patch(color=_MAINT_COLORS[k], label=type_names[k]) for k in present]
        ax_m.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0),
                    ncol=5, fontsize=9, frameon=False)
        ax_m.set_title("机组检修时段（色块为检修；煤电全部列出，其他仅列本周期有检修者）")
        counts = np.array([[sum(1 for type_idx, _, state in rows
                                if type_idx == k and state[t] > 0.5)
                            for t in range(self.T)] for k in present])
        bottom = np.zeros(self.T)
        for j, k in enumerate(present):
            ax_c.bar(x, counts[j], width=1.0, bottom=bottom,
                     color=_MAINT_COLORS[k], label=type_names[k])
            bottom += counts[j]
        _day_ticks(ax_c, self.dates, x)
        ax_c.set_xlim(0.5, self.T + 0.5)
        ax_c.set_ylim(0, max(1.0, float(bottom.max())) + 0.5)
        ax_c.set_ylabel("检修机组数 / 台")
        ax_c.set_title("各时段在检机组数")
        _style(ax_c)
        fig.suptitle(f"海南检修安排｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                     f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "17_检修安排")

    def plot_coal_maintenance_gantt(self, out_dir: str) -> Optional[str]:
        """画 17_煤电完整检修安排：甘特图展示 v_mt_coal 定的完整工期（ceil(24×检修天数) 小时）。"""
        coal = self._units("coal")
        if not coal:
            return None

        # 1. 每台机找 v_mt_coal 开工点，推完整区间 [开工, 开工+工期)
        events = []
        for u in coal:
            v_mt = self._row("v_mt_coal", u["uid"])
            starts = np.where(v_mt > 0.5)[0]
            days = u["static"]["maintenance_day"]
            events.append((int(starts[0]), math.ceil(24 * days), days)
                          if len(starts) else (None, None, days))
        n = len(coal)
        names = _short_labels([u["uid"] for u in coal])

        # 2. 甘特图：浅蓝背景=仿真区间，蓝条=检修区间，右侧文字标注起止与工期
        fig, ax = plt.subplots(figsize=(16.5, max(6.5, 0.38 * n + 2.3)))
        ax.fill_betweenx([0.5, n + 0.5], 0, self.T, color=(0.92, 0.95, 0.98), zorder=0)
        for j, (start, hours, days) in enumerate(events, start=1):
            if start is None:
                label = "无年度检修义务" if days == 0 else f"本周期未安排（年度工期{days:g}天）"
                ax.text(self.T * 1.03, j, label, fontsize=9, color="#737a80",
                        va="center")
                continue
            end = start + hours
            ax.fill_betweenx([j - 0.28, j + 0.28], start, end,
                             color=(0.18, 0.52, 0.68), zorder=2)
            s_time = self.dates[0] + datetime.timedelta(hours=start * self.dt)
            e_time = self.dates[0] + datetime.timedelta(hours=end * self.dt)
            ax.text(self.T * 1.03, j,
                    f"{s_time:%m/%d %H:%M} → {e_time:%m/%d %H:%M}  |  {days:g}天",
                    fontsize=9, va="center")
        ax.axvline(0, ls="--", color="#4d6680", lw=1.0)
        ax.axvline(self.T, ls="--", color="#4d6680", lw=1.0)
        ax.text(0, n + 0.55, "仿真开始", fontsize=9, color="#4d6680", ha="left")
        ax.text(self.T, n + 0.55, "仿真结束", fontsize=9, color="#4d6680", ha="right")
        ax.set_yticks(range(1, n + 1))
        ax.set_yticklabels(names, fontsize=9)
        ax.set_ylim(n + 0.6, 0.4)
        ax.set_xlim(-0.02 * self.T, 1.7 * self.T)
        _day_ticks(ax, self.dates, np.arange(self.T))
        ax.set_title(f"煤电检修安排｜本次仿真{self.T}小时，已记录 "
                     f"{sum(1 for s, _, _ in events if s is not None)} 台检修事件")
        fig.text(0.13, 0.01, "浅蓝背景为本次仿真区间；蓝条为检修完整工期，结束时刻不包含；"
                             "未安排不表示全年无需检修", fontsize=9, color="#666b73")
        fig.tight_layout(rect=(0, 0.03, 1, 1))
        return _save(fig, out_dir, "17_煤电完整检修安排")

    # ── 18 光热电站 ──

    def plot_csp(self, out_dir: str) -> List[str]:
        """画 18_光热电站：每台三联图（集热热量去向 / 储热能量 / 汽轮机出力与状态）。"""
        saved: List[str] = []
        units = self._units("csp")
        for idx, u in enumerate(units, start=1):
            uid = u["uid"]
            st = u["static"]
            p_nom = u["p_nom_wan_kw"]
            # 1. 集热可用热量按模型公式重算，直接供热=可用−弃热−充热（≥0）
            dni = np.asarray(u["timeseries"]["dni_w_per_m2_t"][: self.T])
            q_sf = st["solar_multiple"] * p_nom / st["thermal_to_power_efficiency"] \
                * dni / st["dni_ref_w_per_m2"]
            q_in, q_out = self._row("Q_csp_in", uid), self._row("Q_csp_out", uid)
            q_curt = self._row("Q_csp_curt", uid)
            q_direct = np.maximum(q_sf - q_curt - q_in, 0.0)
            e_csp = self._row("E_csp_hs", uid)
            p_csp = self._row("P_csp", uid)
            u_state = np.round(self._row("u_csp_sp", uid))
            e_min = st["tes_capacity_wan_kwh"] * st["tes_soc_min"]
            e_max = st["tes_capacity_wan_kwh"] * st["tes_soc_max"]
            p_min = p_nom * st["turbine_p_min_ratio"]

            # 2. 三联图
            x = np.arange(self.T)
            fig, (ax_q, ax_e, ax_p) = plt.subplots(3, 1, figsize=(15.5, 10.0))
            ax_q.bar(x, q_direct, width=1.0, color=(0.85, 0.55, 0.20), label="集热直供汽轮机")
            ax_q.bar(x, q_in, width=1.0, bottom=q_direct, color=(0.20, 0.55, 0.72),
                     label="集热充入储热")
            ax_q.bar(x, q_curt, width=1.0, bottom=q_direct + q_in, color=(0.70, 0.70, 0.70),
                     label="弃热")
            ax_q.plot(x, q_out, color=(0.55, 0.30, 0.65), lw=1.4, label="储热放热")
            _day_ticks(ax_q, self.dates, x)
            ax_q.set_xlim(0.5, self.T + 0.5)
            ax_q.set_ylabel("热功率 / 万千瓦t")
            ax_q.set_title("集热场热量去向（柱：可用集热的分配；线：储热放热）")
            ax_q.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=4,
                        fontsize=9, frameon=False)
            _style(ax_q)
            ax_e.plot(x, e_csp, color=(0.20, 0.45, 0.70), lw=1.6)
            ax_e.axhline(e_min, ls="--", color="k", lw=1.0)
            ax_e.axhline(e_max, ls="--", color="k", lw=1.0)
            _day_ticks(ax_e, self.dates, x)
            ax_e.set_xlim(0.5, self.T + 0.5)
            ax_e.set_ylabel("储热量 / 万千瓦时t")
            ax_e.set_title("储热系统能量（虚线为上下限）")
            _style(ax_e)
            ax_p.bar(x, p_csp, width=1.0, color=(0.85, 0.45, 0.20))
            ax_p.axhline(p_nom, ls="--", color="k", lw=1.0, label="额定")
            ax_p.axhline(p_min, ls="--", color="r", lw=1.0, label="最小技术出力")
            ax_p.plot(x, u_state * p_nom, color="#4d4d4d", lw=0.8, label="运行状态(缩放)")
            _day_ticks(ax_p, self.dates, x)
            ax_p.set_xlim(0.5, self.T + 0.5)
            ax_p.set_ylabel("电功率 / 万千瓦")
            ax_p.set_title("汽轮机出力与运行状态")
            ax_p.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3,
                        fontsize=9, frameon=False)
            _style(ax_p)
            label = _short_labels([uid])[0]
            fig.suptitle(f"光热电站 {label}｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                         f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
            fig.tight_layout()
            name = "18_光热电站" if len(units) == 1 else f"18_光热电站_{idx}"
            saved.append(_save(fig, out_dir, name))
        return saved

    # ── 19 新能源友好电站 ──

    def plot_friendly(self, out_dir: str) -> List[str]:
        """画 19_新能源友好电站：每站四联图（风电 / 光伏 / 站内储能 / 对外净出力）。"""
        saved: List[str] = []
        for idx, s in enumerate(self._stations(), start=1):
            uid = s["uid"]
            w_out, w_ch = self._row("P_fr_wind_out", uid), self._row("P_fr_wind_ch", uid)
            w_curt = self._row("P_fr_wind_curt", uid)
            p_out, p_ch = self._row("P_fr_pv_out", uid), self._row("P_fr_pv_ch", uid)
            p_curt = self._row("P_fr_pv_curt", uid)
            es_d, es_c = self._row("P_fr_es_d", uid), self._row("P_fr_es_c", uid)
            grid_ch = self._row("P_fr_grid_ch", uid)
            w_avail = np.asarray(s["wind"]["available_t"][: self.T])
            p_avail = np.asarray(s["pv"]["available_t"][: self.T])
            soc = 100.0 * self._row("E_fr_es", uid) / s["battery"]["energy_wan_kwh"]
            net = self._row("P_fr_out", uid)
            x = np.arange(self.T)

            # 1. 四联图
            fig, (ax_w, ax_v, ax_s, ax_n) = plt.subplots(4, 1, figsize=(15.5, 12.5))
            ax_w.bar(x, w_out, width=1.0, color=(0.20, 0.60, 0.72), label="风电直送")
            ax_w.bar(x, w_ch, width=1.0, bottom=w_out, color=(0.55, 0.40, 0.72),
                     label="风电充储能")
            ax_w.bar(x, w_curt, width=1.0, bottom=w_out + w_ch, color=(0.72, 0.72, 0.72),
                     label="弃风")
            ax_w.plot(x, w_avail, color="k", lw=0.9, label="风电可用")
            _day_ticks(ax_w, self.dates, x)
            ax_w.set_xlim(0.5, self.T + 0.5)
            ax_w.set_ylabel("万千瓦")
            ax_w.set_title(f"风电（装机 {s['wind']['p_nom_wan_kw']:.1f} 万千瓦）")
            ax_w.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=4,
                        fontsize=9, frameon=False)
            _style(ax_w)
            ax_v.bar(x, p_out, width=1.0, color=(0.92, 0.70, 0.20), label="光伏直送")
            ax_v.bar(x, p_ch, width=1.0, bottom=p_out, color=(0.55, 0.40, 0.72),
                     label="光伏充储能")
            ax_v.bar(x, p_curt, width=1.0, bottom=p_out + p_ch, color=(0.72, 0.72, 0.72),
                     label="弃光")
            ax_v.plot(x, p_avail, color="k", lw=0.9, label="光伏可用")
            _day_ticks(ax_v, self.dates, x)
            ax_v.set_xlim(0.5, self.T + 0.5)
            ax_v.set_ylabel("万千瓦")
            ax_v.set_title(f"光伏（装机 {s['pv']['p_nom_wan_kw']:.1f} 万千瓦）")
            ax_v.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=4,
                        fontsize=9, frameon=False)
            _style(ax_v)
            neg_in = -(es_c - grid_ch)
            ax_s.bar(x, es_d, width=1.0, color=(0.20, 0.60, 0.40), label="放电")
            ax_s.bar(x, neg_in, width=1.0, bottom=es_d, color=(0.55, 0.40, 0.72),
                     label="站内新能源充电")
            ax_s.bar(x, -grid_ch, width=1.0, bottom=es_d + neg_in, color=(0.85, 0.35, 0.30),
                     label="电网充电")
            ax_s.axhline(0, color="#666666", lw=0.8)
            _day_ticks(ax_s, self.dates, x)
            ax_s.set_xlim(0.5, self.T + 0.5)
            ax_s.set_ylabel("储能功率 / 万千瓦（放电为正）")
            ax_s.set_title(f"站内储能（{s['battery']['power_wan_kw']:.1f} 万千瓦 / "
                           f"{s['battery']['energy_wan_kwh']:.1f} 万千瓦时）")
            ax_s2 = ax_s.twinx()
            ax_s2.plot(x, soc, color="#262626", lw=1.5)
            ax_s2.set_ylabel("SOC / %")
            ax_s2.set_ylim(0, 100)
            ax_s2.spines["top"].set_visible(False)
            ax_s.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=4,
                        fontsize=9, frameon=False)
            _style(ax_s)
            ax_n.bar(x, w_out, width=1.0, color=(0.20, 0.60, 0.72), label="风电直送")
            ax_n.bar(x, p_out, width=1.0, bottom=w_out, color=(0.92, 0.70, 0.20),
                     label="光伏直送")
            ax_n.bar(x, es_d, width=1.0, bottom=w_out + p_out, color=(0.20, 0.60, 0.40),
                     label="储能放电")
            ax_n.bar(x, -grid_ch, width=1.0, bottom=w_out + p_out + es_d,
                     color=(0.85, 0.35, 0.30), label="电网充电（扣除）")
            ax_n.plot(x, net, color="k", lw=1.2, label="对外净出力")
            ax_n.axhline(0, color="#666666", lw=0.8)
            _day_ticks(ax_n, self.dates, x)
            ax_n.set_xlim(0.5, self.T + 0.5)
            ax_n.set_ylabel("万千瓦")
            ax_n.set_title("电站对外净出力")
            ax_n.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=5,
                        fontsize=9, frameon=False)
            _style(ax_n)
            label = _short_labels([uid])[0]
            fig.suptitle(f"新能源友好电站 {label}｜{self.dates[0]:%Y/%m/%d %H:%M} 至 "
                         f"{self.dates[-1]:%m/%d %H:%M}｜{self.T}小时", fontsize=13)
            fig.tight_layout()
            name = "19_新能源友好电站" if len(self._stations()) == 1 \
                else f"19_新能源友好电站_{idx}"
            saved.append(_save(fig, out_dir, name))
        return saved

    # ── 总入口 ──

    # ── 01 成本构成 / 11 度电成本 / 12 分设备电价 ──
    # 口径同 plot_hainan_results.m「八、成本构成分析」L173-201 与「十一点一、投资与度电
    # 成本分析」L679-857：分电源度电成本 =（年化投资+固定运维+燃料及变动+排放）/本周期
    # 发电量；系统度电成本 = 电源侧全部成本（含 DR、省间互济）/本省实际供电量（响应后
    # 负荷−失负荷）；弃电/失负荷/备用不足是模型惩罚，主口径不计、另给含惩罚对照。
    # 投资按 T/8760 折算，短周期结果受季节代表性影响（MATLAB 同注）。

    def _cost_period_ratio(self) -> float:
        """固定运维/年化投资的周期折算比例 T·Δt/H_ref（各模块 fixed_cost_ratio 口径）。"""
        ref = self.data["system"]["static"].get("fixed_cost_reference_hours", 8760)
        return self.T * self.dt / ref

    def _cost_rows(self) -> List[Dict[str, Any]]:
        """逐台重算四段费用（万元）与本周期发电量，行序同 _COST_TYPES 十四类。

        Returns:
            List[Dict[str, Any]]: 每台一行，键 type/name/cap/energy/inv/fom/var/emis。
        """
        T, dt = self.T, self.dt
        ratio = self._cost_period_ratio()
        r_disc = self.data["system"]["static"]["discount_rate"]

        def crf(lifetime: float) -> float:
            # CRF=r/(1-(1+r)^-n)，r=0 取 1/n（synergy_hainan_30_quick.m L2126-2132）
            return 1.0 / lifetime if r_disc == 0 else r_disc / (1.0 - (1.0 + r_disc) ** (-lifetime))

        def ann(st: dict, cap: float) -> float:
            return st["inv_cost_wan_yuan_per_wan_kw"] * cap * crf(st["lifetime_years"]) * T * dt / 8760

        rows: List[Dict[str, Any]] = []

        def add(type_: str, name: str, cap: float, energy: float,
                inv: float, fom: float, var: float, emis: float) -> None:
            rows.append({"type": type_, "name": name, "cap": cap, "energy": energy,
                         "inv": inv, "fom": fom, "var": var, "emis": emis})

        # 煤电：燃料=折线煤耗×标煤价（B=(node0·u+Σs_k·δ_k)×1e4，δ/u 取解值，同 coal.py
        # 成本2），启停取解的 y_st/y_sd，排放=煤耗×四项因子与单价（coal.py 成本4 同式）
        for unit in self._units("coal"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            p_lo = p_nom * min(st["p_min_ratio_heating"], st["p_min_ratio_nonheating"])
            p_hi = p_nom * (1 - min(st["p_max_derate_ratio_heating"],
                                    st["p_max_derate_ratio_nonheating"]))
            dp = (p_hi - p_lo) / 5.0
            node_b = [st["fuel_a"] * p * p + st["fuel_b"] * p + st["fuel_c"]
                      for p in (p_lo + dp * k for k in range(6))]
            slopes = [(node_b[k + 1] - node_b[k]) / dp for k in range(5)]
            delta = self._g(f"delta_coal_{uid}")
            coal_rate = node_b[0] * self._row("u_coal", uid)  # 吨标煤/h
            for k in range(5):
                coal_rate = coal_rate + slopes[k] * np.array(
                    [delta.get((uid, k, t), 0.0) for t in range(T)])
            coal_rate = coal_rate * 1e4
            env_rate = (st["co2_factor_t_per_t_coal"] * st["co2_price_yuan_per_t"]
                        + st["so2_factor_kg_per_t_coal"] * st["so2_price_yuan_per_kg"]
                        + st["nox_factor_kg_per_t_coal"] * st["nox_price_yuan_per_kg"]
                        + st["dust_factor_kg_per_t_coal"] * st["dust_price_yuan_per_kg"])
            energy = self._row("P_coal", uid).sum() * dt
            add("煤电", uid, p_nom, energy, ann(st, p_nom),
                st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760,
                coal_rate.sum() * st["fuel_price_delivered_wan_yuan_t"]
                + st["startup_cost_wan_yuan"] * self._row("y_st_coal", uid).sum()
                + st["shutdown_cost_wan_yuan"] * self._row("y_sd_coal", uid).sum(),
                coal_rate.sum() * env_rate / 1e4)

        # 气电：燃料=P×q×气价、碳=P×γ_power×碳价/1e4（gas.py 成本(1)/(4) 代数等价式）
        for unit in self._units("gas"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            p = self._row("P_gas", uid)
            add("气电", uid, p_nom, p.sum() * dt, ann(st, p_nom),
                st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760,
                p.sum() * st["fuel_cost_wan_yuan_per_wan_kwh"]
                * st["fuel_price_delivered_wan_yuan_per_nm3"]
                + st["startup_cost_wan_yuan"] * self._row("y_st_gas", uid).sum()
                + st["shutdown_cost_wan_yuan"] * self._row("y_sd_gas", uid).sum(),
                p.sum() * st["co2_factor_t_per_wan_kwh"] * st["co2_price_yuan_per_t"] / 1e4)

        # 生物质：燃料线性+启停取 y_st_bio/y_sd_bio（biomass.py 成本段同式）
        for unit in self._units("biomass"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            energy = self._row("P_bio", uid).sum() * dt
            add("生物质", uid, p_nom, energy, ann(st, p_nom),
                st["fom_wan_yuan_per_wan_kw_year"] * p_nom * ratio,
                st["fuel_cost_wan_yuan_per_wan_kwh"] * energy
                + st["startup_cost_wan_yuan"] * self._row("y_st_bio", uid).sum()
                + st["shutdown_cost_wan_yuan"] * self._row("y_sd_bio", uid).sum(), 0.0)

        # 核电：燃料线性（nuclear.py 成本段同式）
        for unit in self._units("nuclear"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            energy = self._row("P_nuc", uid).sum() * dt
            add("核电", uid, p_nom, energy, ann(st, p_nom),
                st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760,
                st["fuel_cost_wan_yuan_per_wan_kwh"] * energy, 0.0)

        # 常规水电：仅固定运维（弃水惩罚属系统弃电项，不进设备费用）
        for unit in self._units("hydro"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            add("常规水电", uid, p_nom, self._row("P_hydro", uid).sum() * dt,
                ann(st, p_nom), st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760,
                0.0, 0.0)

        # 风电按陆/海拆类、光伏；仅固定运维（弃电惩罚属系统弃电项）
        for kind, type_ in (("on", "陆上风电"), ("off", "海上风电"), (None, "普通光伏")):
            res = "wind" if kind else "pv"
            for farm in self._farms(res):
                if kind and ("海风" in farm["uid"]) != (kind == "off"):
                    continue
                st, p_nom = farm["static"], farm["p_nom_wan_kw"]
                add(type_, farm["uid"], p_nom, self._row(f"P_{res}_act", farm["uid"]).sum() * dt,
                    ann(st, p_nom), st["om_wan_yuan_per_wan_kw_year"] * p_nom * ratio, 0.0, 0.0)

        # 光热：固定运维+变动运维（csp.py 成本段同式；弃热不定价不进目标）
        for unit in self._units("csp"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            energy = self._row("P_csp", uid).sum() * dt
            add("光热", uid, p_nom, energy, ann(st, p_nom),
                st["fom_wan_yuan_per_wan_kw_year"] * p_nom * ratio,
                st["vom_wan_yuan_per_wan_kwh"] * energy, 0.0)

        # 友好站：FOM=风/光 om×容量×T/8760+电池 capex×om_ratio（模块口径：末项不折算）；
        # 变动=电池老化 degradation×Σ(充+放)×dt（re_integrated.py 成本段同式）；
        # 投资按风+光容量年化（MATLAB Inv_fr 口径，不含站内电池）
        for station in self._stations():
            uid = station["uid"]
            wind, pv, bat = station["wind"], station["pv"], station["battery"]
            w_cap, p_cap = wind["p_nom_wan_kw"], pv["p_nom_wan_kw"]
            e_cap, p_bat = bat["energy_wan_kwh"], bat["power_wan_kw"]
            capex = (p_bat * bat["capex_power_wan_yuan_per_wan_kw"]
                     + e_cap * bat["capex_energy_wan_yuan_per_wan_kwh"])
            degrade = capex * bat["replacement_factor"] / (2 * e_cap * bat["cycle_life"])
            throughput = (self._row("P_fr_es_c", uid) + self._row("P_fr_es_d", uid)).sum() * dt
            add("新能源友好站", uid, w_cap + p_cap,
                self._row("P_fr_out", uid).sum() * dt,
                ann(wind, w_cap) + ann(pv, p_cap),
                (wind["om_wan_yuan_per_wan_kw_year"] * w_cap
                 + pv["om_wan_yuan_per_wan_kw_year"] * p_cap + capex * bat["om_ratio_per_year"]) * T / 8760,
                degrade * throughput, 0.0)

        # 抽水蓄能：仅固定运维
        for unit in self._units("pumped_hydro"):
            uid, st, p_nom = unit["uid"], unit["static"], unit["p_nom_wan_kw"]
            add("抽水蓄能", uid, p_nom, self._row("P_ps_g", uid).sum() * dt,
                ann(st, p_nom), st["fom_wan_yuan_per_wan_kw_year"] * p_nom * ratio, 0.0, 0.0)

        # 独立电化学储能：FOM=(功率+能量两项)×折算（storage.py §4.5 口径）；
        # 投资按功率/能量两键分别年化（电池无单一 inv_cost 键，对标 Excel 两成本列）
        for unit in self._units("battery"):
            uid, st = unit["uid"], unit["static"]
            p_nom, e_nom = unit["power_wan_kw"], unit["energy_wan_kwh"]
            om_power = st["capex_power_wan_yuan_per_wan_kw"] * st["om_ratio_per_year"]
            om_energy = st["capex_energy_wan_yuan_per_wan_kwh"] * st["om_ratio_per_year"]
            ann_factor = crf(st["lifetime_years"]) * T * dt / 8760
            add("独立电化学储能", uid, p_nom, self._row("P_bat_d", uid).sum() * dt,
                (st["capex_power_wan_yuan_per_wan_kw"] * p_nom
                 + st["capex_energy_wan_yuan_per_wan_kwh"] * e_nom) * ann_factor,
                (om_power * p_nom + om_energy * e_nom) * ratio, 0.0, 0.0)

        # 氢储能：FOM=电解槽+储罐+燃料电池三段（storage.py 口径），投资按燃料电池功率
        for unit in self._units("hydrogen"):
            uid, st = unit["uid"], unit["static"]
            p_fc = st["fuelcell_power_wan_kw"]
            add("氢储能", uid, p_fc, self._row("P_h2_fc", uid).sum() * dt, ann(st, p_fc),
                (st["fom_electrolyzer_wan_yuan_per_wan_kw_year"] * st["electrolyzer_power_wan_kw"]
                 + st["fom_tank_wan_yuan_per_kg_year"] * st["tank_capacity_kg"]
                 + st["fom_fuelcell_wan_yuan_per_wan_kw_year"] * p_fc) * ratio, 0.0, 0.0)

        # 压缩空气储能：FOM 两项+补燃燃料费（storage.py 口径）
        for unit in self._units("caes"):
            uid, st = unit["uid"], unit["static"]
            p_nom, e_nom = unit["power_wan_kw"], unit["energy_wan_kwh"]
            fuel = 0.0
            if ("fuel_consumption_per_wan_kwh" in st or "fuel_price_wan_yuan_per_unit" in st):
                fuel = st["fuel_consumption_per_wan_kwh"] * st["fuel_price_wan_yuan_per_unit"]
            add("压缩空气储能", uid, p_nom, self._row("P_caes_d", uid).sum() * dt,
                ann(st, p_nom),
                (st["om_power_wan_yuan_per_wan_kw_year"] * p_nom
                 + st["om_energy_wan_yuan_per_wan_kwh_year"] * e_nom) * ratio,
                fuel * self._row("P_caes_d", uid).sum() * dt, 0.0)
        return rows

    def _system_costs(self) -> Dict[str, float]:
        """系统级费用项（万元）与本省实际供电量，口径同 MATLAB CostSummary/C_curt 汇总。

        Returns:
            Dict[str, float]: 键 dr/curtail/shed/inter/hot_short/cold_short（万元）
            与 served（万千瓦时，响应后负荷−失负荷）。
        """
        T, dt = self.T, self.dt
        static = self.data["system"]["static"]
        dr = 0.0
        for zone in self.data["zones"]:
            for comp in zone.get("demand_response", {}).get("companies", []):
                cst = comp["static"]
                dr += cst["fixed_om_wan_yuan"] * T / 8760
                dr += self._row("P_dr_cut", comp["uid"]).sum() * dt * cst["cost_wan_yuan_per_wan_kwh"]

        # 弃电惩罚：风光场站 + 友好站弃风弃光 + 水电弃水（光热弃热不定价，不在目标内）
        curtail = 0.0
        for res in ("wind", "pv"):
            for farm in self._farms(res):
                curtail += self._row(f"P_{res}_curt", farm["uid"]).sum() * dt \
                    * farm["static"]["curtail_penalty_wan_yuan_per_wan_kwh"]
        for station in self._stations():
            uid = station["uid"]
            curtail += (self._row("P_fr_wind_curt", uid)
                        * station["wind"]["curtail_penalty_wan_yuan_per_wan_kwh"]
                        + self._row("P_fr_pv_curt", uid)
                        * station["pv"]["curtail_penalty_wan_yuan_per_wan_kwh"]).sum() * dt
        for unit in self._units("hydro"):
            group = self._g(f"E_hydro_curt_{unit['uid']}")
            curtail += sum(group.values()) * unit["static"].get(
                "curtail_water_penalty_wan_yuan_per_wan_kwh", 0.0)

        shed = 0.0
        for zone in self.data["zones"]:
            shed += self._row("P_shed", zone["zone_id"]).sum() * dt \
                * zone["load"]["static"]["shed_penalty_wan_yuan_per_wan_kwh"]

        inter = sum(self._g("P_inter_export").values()) * dt \
            * static["inter_export_penalty_wan_yuan_per_wan_kwh"]
        hot = sum(self._g("R_hot_shortage").values()) * dt \
            * static["hot_reserve_shortage_wan_yuan_per_wan_kwh"]
        cold = sum(self._g("R_cold_shortage").values()) * dt \
            * static["cold_reserve_shortage_wan_yuan_per_wan_kwh"]
        served = (self._load_series(True) - self._sum("P_shed", None)).sum() * dt
        return {"dr": dr, "curtail": curtail, "shed": shed, "inter": inter,
                "hot_short": hot, "cold_short": cold, "served": served}

    @staticmethod
    def _cost_label(value: float) -> str:
        """成本面板数值标注（同 MATLAB：0 记 0，绝对值<0.01 用四位有效数字，否则两位小数）。"""
        if abs(value) < 1e-10:
            return "0"
        return f"{value:.4g}" if abs(value) < 0.01 else f"{value:.2f}"

    def _cost_barh(self, ax, names: List[str], values: List[float], title: str,
                   color: tuple) -> None:
        """成本构成面板单条 barh（横轴独立、带数值标注，同 MATLAB costPanel 画法）。"""
        if not values:
            values, names = [0.0], ["无此项费用"]
        ax.barh(np.arange(len(values)), values, 0.65, color=color, edgecolor="none")
        scale = max(1.0, max(abs(v) for v in values))
        for i, v in enumerate(values):
            ax.text(v + 0.02 * scale, i, " " + self._cost_label(v),
                    fontsize=9, va="center")
        ax.set_yticks(np.arange(len(names)))
        ax.set_yticklabels(names, fontsize=9)
        ax.invert_yaxis()
        ax.set_xlim(min(0.0, min(values)) * 1.2, scale * 1.35)
        ax.set_xlabel("成本 / 万元")
        ax.set_title(title, fontsize=11)
        ax.grid(axis="x", alpha=0.12)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    def plot_cost_composition(self, out_dir: str) -> str:
        """画 01_成本构成：六联 barh（总览+发电变动+各类 FOM+排放+储能变动+系统其他）。"""
        rows = self._cost_rows()
        sysc = self._system_costs()

        def agg(field: str, storage: Optional[bool] = None) -> List[float]:
            return [sum(r[field] for r in rows
                        if r["type"] == t and (storage is None
                                               or _COST_STORAGE_MASK[_COST_TYPES.index(t)] == storage))
                    for t in _COST_TYPES]

        gen_cost = sum(r["fom"] + r["var"] + r["emis"] for r in rows
                       if not _COST_STORAGE_MASK[_COST_TYPES.index(r["type"])])
        sto_cost = sum(r["fom"] + r["var"] for r in rows
                       if _COST_STORAGE_MASK[_COST_TYPES.index(r["type"])])
        total = gen_cost + sto_cost + sysc["dr"] + sysc["curtail"] + sysc["shed"] \
            + sysc["inter"] + sysc["hot_short"] + sysc["cold_short"]

        emis_types = [t for t, v in zip(_COST_TYPES, agg("emis")) if abs(v) > 1e-10]
        other_names = ["需求响应", "弃电惩罚", "失负荷惩罚", "省间互济", "热备用不足费用", "冷备用不足费用"]
        other_vals = [sysc["dr"], sysc["curtail"], sysc["shed"], sysc["inter"],
                      sysc["hot_short"], sysc["cold_short"]]
        panels = [
            (["发电成本", "储能成本"] + other_names,
             [gen_cost, sto_cost] + other_vals, "目标函数总览"),
            (_COST_TYPES, agg("var", storage=False), "发电设备：燃料、启停及变动费用"),
            (_COST_TYPES, agg("fom"), "各类设备：固定运维"),
            (emis_types or ["无排放费用"], agg("emis") if emis_types else [0.0],
             "各类设备：碳排放与污染物费用"),
            (_COST_TYPES, agg("var", storage=True), "储能设备：补燃燃料费用"),
            (other_names, other_vals, "需求响应及系统其他费用"),
        ]
        fig, axes = plt.subplots(2, 3, figsize=(18.0, 10.5))
        for ax, (names, values, title), color in zip(
                axes.flat, panels, _COST_PANEL_COLORS):
            self._cost_barh(ax, names, values, title, color)
        fig.suptitle(f"海南成本构成｜全周期{self.T}小时，总成本（运行费用重算）{total:.2f} 万元",
                     fontsize=13)
        fig.tight_layout()
        return _save(fig, out_dir, "01_成本构成")

    def plot_lcoe(self, out_dir: str) -> str:
        """画 11_度电成本：左=14 类电源四段 stacked 度电成本，右=系统分项折合度电。"""
        rows = self._cost_rows()
        sysc = self._system_costs()
        inv_all = sum(r["inv"] for r in rows)

        def agg(field: str) -> List[float]:
            return [sum(r[field] for r in rows if r["type"] == t) for t in _COST_TYPES]

        energy = [sum(r["energy"] for r in rows if r["type"] == t) for t in _COST_TYPES]
        parts = np.array([agg("inv"), agg("fom"), agg("var"), agg("emis")])  # (4, 14)
        show = [i for i, e in enumerate(energy) if e > 1e-6]
        lcoe = np.divide(parts.sum(axis=0), energy,
                         out=np.full(len(energy), np.nan), where=np.array(energy) > 1e-6)

        fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(15.0, 7.8))
        y = np.arange(len(show))
        left = np.zeros(len(show))
        for k in range(4):
            seg = np.divide(parts[k], energy, out=np.zeros(len(energy)),
                            where=np.array(energy) > 1e-6)
            vals = seg[show]
            ax_l.barh(y, vals, 0.65, left=left, color=_LCOE_COLORS[k],
                      edgecolor="none", label=["年化投资", "固定运维", "燃料及变动", "排放"][k])
            left += vals
        for i, v in zip(y, lcoe[show]):
            ax_l.text(max(v, 0.0), i, f" {v:.3f}", fontsize=9, va="center",
                      color=(0.25, 0.28, 0.32))
        ax_l.set_yticks(y)
        ax_l.set_yticklabels([_COST_TYPES[i] for i in show], fontsize=9)
        ax_l.invert_yaxis()
        ax_l.set_xlabel("度电成本 / 元/kWh")
        ax_l.set_title("分电源度电成本")
        ax_l.legend(loc="lower right", fontsize=8, frameon=False)
        ax_l.grid(axis="x", alpha=0.12)
        ax_l.set_axisbelow(True)
        ax_l.spines["top"].set_visible(False)
        ax_l.spines["right"].set_visible(False)

        sys_names = ["年化投资", "固定运维", "燃料及变动", "排放", "需求响应", "省间互济"]
        sys_vals = [inv_all, sum(agg("fom")), sum(agg("var")), sum(agg("emis")),
                    sysc["dr"], sysc["inter"]]
        served = sysc["served"]
        per_kwh = [v / served for v in sys_vals] if served > 1e-9 else [0.0] * 6
        penalty = (sysc["curtail"] + sysc["shed"] + sysc["hot_short"] + sysc["cold_short"]) / served \
            if served > 1e-9 else 0.0
        system_lcoe = sum(per_kwh)
        ax_r.barh(np.arange(6), per_kwh, 0.65, color=(0.16, 0.43, 0.65), edgecolor="none")
        for i, v in enumerate(per_kwh):
            ax_r.text(max(v, 0.0), i, f" {v:.4f}", fontsize=9, va="center",
                      color=(0.25, 0.28, 0.32))
        ax_r.set_yticks(np.arange(6))
        ax_r.set_yticklabels(sys_names, fontsize=9)
        ax_r.invert_yaxis()
        ax_r.set_xlabel("折合度电 / 元/kWh")
        ax_r.set_title(f"系统度电成本 {system_lcoe:.4f} 元/kWh"
                       f"（含弃电、失负荷及备用不足费用 {system_lcoe + penalty:.4f}）", fontsize=11)
        ax_r.grid(axis="x", alpha=0.12)
        ax_r.set_axisbelow(True)
        ax_r.spines["top"].set_visible(False)
        ax_r.spines["right"].set_visible(False)

        rate_pct = self.data["system"]["static"]["discount_rate"] * 100
        fig.suptitle(f"海南度电成本｜全部{self.T}小时，本省供电量{served / 1e5:.2f}亿kWh",
                     fontsize=13)
        fig.text(0.5, 0.015, f"投资按折现率{rate_pct:.1f}%、寿命期等额年化并按T/8760计入；"
                             "储能按放电量、友好站按净上网计；弃电与失负荷惩罚不计入主口径",
                 ha="center", fontsize=9)
        fig.tight_layout(rect=(0, 0.03, 1, 1))
        return _save(fig, out_dir, "11_度电成本")

    def plot_unit_price(self, out_dir: str) -> str:
        """画 12_分设备电价：逐台四段 stacked 度电成本（保本上网电价，MATLAB 口径为表）。"""
        rows = [r for r in self._cost_rows() if r["energy"] > 1e-6]
        if not rows:
            return ""
        labels = [f"{r['type']} {s}" for r, s in zip(rows, _short_labels([r["name"] for r in rows]))]
        parts = np.array([[r["inv"], r["fom"], r["var"], r["emis"]] for r in rows])  # (n, 4)
        energy = np.array([r["energy"] for r in rows])
        segs = (parts.T / energy).T  # 元/kWh（万元/万千瓦时 = 元/kWh）
        lcoe = segs.sum(axis=1)

        fig, ax = plt.subplots(figsize=(13.0, max(7.0, 0.32 * len(rows) + 2.5)))
        y = np.arange(len(rows))
        left = np.zeros(len(rows))
        for k, (name, color) in enumerate(zip(["年化投资", "固定运维", "燃料及变动", "排放"],
                                              _LCOE_COLORS)):
            ax.barh(y, segs[:, k], 0.65, left=left, color=color, edgecolor="none", label=name)
            left += segs[:, k]
        for i, v in enumerate(lcoe):
            ax.text(max(v, 0.0), i, f" {v:.3f}", fontsize=8, va="center",
                    color=(0.25, 0.28, 0.32))
        ax.set_yticks(y)
        ax.set_yticklabels(labels, fontsize=8)
        ax.invert_yaxis()
        ax.set_xlabel("度电成本 / 元/kWh")
        rate_pct = self.data["system"]["static"]["discount_rate"] * 100
        ax.set_title(f"分设备电价（逐台度电成本）｜覆盖投资（折现率{rate_pct:.1f}%）、运维、"
                     "燃料与排放的保本上网电价，不含税费与输配电费", fontsize=11)
        ax.legend(loc="lower right", fontsize=8, frameon=False)
        ax.grid(axis="x", alpha=0.12)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        fig.tight_layout()
        return _save(fig, out_dir, "12_分设备电价")

    def plot_all(self, out_dir: str) -> List[str]:
        """依序画全部结果图，返回保存路径列表（无设备的图自动跳过）。"""
        os.makedirs(out_dir, exist_ok=True)
        saved: List[str] = []
        single = (self.plot_operation, self.plot_thermal, self.plot_device_stats,
                  self.plot_renewable, self.plot_hydro, self.plot_shed,
                  self.plot_dr, self.plot_reserve, self.plot_maintenance,
                  self.plot_coal_maintenance_gantt, self.plot_cost_composition,
                  self.plot_lcoe, self.plot_unit_price)
        multi = (self.plot_pumped_hydro, self.plot_storage, self.plot_csp,
                 self.plot_friendly)
        for plot in single:
            path = plot(out_dir)
            if path:
                saved.append(path)
        for plot in multi:
            result = plot(out_dir)
            saved += result if isinstance(result, list) else [result]
        return saved


# ─────────────────────────────────────────────────────────────────────────────
# 输入概览图（无需求解结果，直接读原始 JSON）
# ─────────────────────────────────────────────────────────────────────────────

_INPUT_COLORS = [(0.36, 0.40, 0.46), (0.76, 0.48, 0.29), (0.57, 0.46, 0.70),
                 (0.53, 0.64, 0.31), (0.30, 0.67, 0.72), (0.15, 0.43, 0.64),
                 (0.18, 0.53, 0.44), (0.31, 0.70, 0.58), (0.95, 0.71, 0.23),
                 (0.88, 0.47, 0.27), (0.67, 0.36, 0.54)]


def plot_input_overview(raw: dict, out_dir: str) -> List[str]:
    """画输入概览三图（对应 plot_input_overview.m：装机/储能配置/负荷风光资源），返回保存路径列表。

    Args:
        raw (dict): DataLoader.load() 的原始数据（全年长度）。
        out_dir (str): png 输出目录。

    Returns:
        List[str]: 保存的 png 路径列表。
    """
    os.makedirs(out_dir, exist_ok=True)

    def units(seg: str) -> List[dict]:
        return [u for z in raw.get("zones", []) for u in z.get(seg, {}).get("units", [])]

    def farms(res: str) -> List[dict]:
        return [f for z in raw.get("zones", []) for f in z.get(res, {}).get("farms", [])]

    def stations() -> List[dict]:
        return [s for z in raw.get("zones", [])
                for s in z.get("re_integrated", {}).get("stations", [])]

    zones = raw.get("zones", [])
    T = raw["system"]["periods"]
    dt = raw["system"]["timestep_h"]
    dates = [datetime.datetime(raw["system"]["year"], 1, 1)
             + datetime.timedelta(hours=t * dt) for t in range(T)]
    saved: List[str] = []

    # ── 一、设备装机及分区（输入01）──
    # 1. 十一类发电装机的容量与记录数（风电按陆/海拆列，友好站按站内风光容量计）
    on_cap = sum(f["p_nom_wan_kw"] for f in farms("wind") if "海风" not in f["uid"])
    off_cap = sum(f["p_nom_wan_kw"] for f in farms("wind") if "海风" in f["uid"])
    types = ["煤电", "气电", "核电", "生物质", "径流式水电", "库容式水电",
             "陆上风电", "海上风电", "光伏", "光热", "友好电站"]
    caps = [sum(u["p_nom_wan_kw"] for u in units("coal")),
            sum(u["p_nom_wan_kw"] for u in units("gas")),
            sum(u["p_nom_wan_kw"] for u in units("nuclear")),
            sum(u["p_nom_wan_kw"] for u in units("biomass")),
            sum(u["p_nom_wan_kw"] for u in units("hydro") if u["type"] == "ror"),
            sum(u["p_nom_wan_kw"] for u in units("hydro") if u["type"] == "res"),
            on_cap, off_cap,
            sum(f["p_nom_wan_kw"] for f in farms("pv")),
            sum(u["p_nom_wan_kw"] for u in units("csp")),
            sum(s["wind"]["p_nom_wan_kw"] + s["pv"]["p_nom_wan_kw"] for s in stations())]
    # 记录数只数正容量记录（MATLAB nnz(c>0) 口径，容量 0 的诉求占位不计）
    def pos_count(vals) -> int:
        return sum(1 for v in vals if v > 0)

    counts = [pos_count(u["p_nom_wan_kw"] for u in units("coal")),
              pos_count(u["p_nom_wan_kw"] for u in units("gas")),
              pos_count(u["p_nom_wan_kw"] for u in units("nuclear")),
              pos_count(u["p_nom_wan_kw"] for u in units("biomass")),
              pos_count(u["p_nom_wan_kw"] for u in units("hydro") if u["type"] == "ror"),
              pos_count(u["p_nom_wan_kw"] for u in units("hydro") if u["type"] == "res"),
              pos_count(f["p_nom_wan_kw"] for f in farms("wind") if "海风" not in f["uid"]),
              pos_count(f["p_nom_wan_kw"] for f in farms("wind") if "海风" in f["uid"]),
              pos_count(f["p_nom_wan_kw"] for f in farms("pv")),
              pos_count(u["p_nom_wan_kw"] for u in units("csp")),
              pos_count(s["wind"]["p_nom_wan_kw"] + s["pv"]["p_nom_wan_kw"]
                        for s in stations())]

    # 2. 三联图：分类装机 barh、记录数 barh、分区堆叠柱（底行横跨）
    fig = plt.figure(figsize=(15.0, 9.0))
    gs_in = fig.add_gridspec(2, 2)
    ax_c = fig.add_subplot(gs_in[0, 0])
    ax_n = fig.add_subplot(gs_in[0, 1])
    ax_z = fig.add_subplot(gs_in[1, :])
    y = np.arange(len(types))
    ax_c.barh(y, caps, color=_INPUT_COLORS)
    for i, v in enumerate(caps):
        ax_c.text(v, i, f"  {v:.2f}", fontsize=9, va="center")
    ax_c.set_yticks(y)
    ax_c.set_yticklabels(types)
    ax_c.invert_yaxis()
    ax_c.set_xlim(0, max(max(caps), 1.0) * 1.2)
    ax_c.set_xlabel("发电装机 / 万千瓦")
    ax_c.set_title("各类发电装机（不含储能功率）")
    _style(ax_c)
    ax_n.barh(y, counts, color=(0.27, 0.52, 0.66))
    for i, v in enumerate(counts):
        ax_n.text(v, i, f"  {v}", fontsize=9, va="center")
    ax_n.set_yticks(y)
    ax_n.set_yticklabels(types)
    ax_n.invert_yaxis()
    ax_n.set_xlim(0, max(max(counts), 1) * 1.2)
    ax_n.set_xlabel("正容量输入记录数")
    ax_n.set_title("设备数量口径（聚合记录不等于实际台数）")
    _style(ax_n)
    seg_map = {"煤电": "coal", "气电": "gas", "核电": "nuclear", "生物质": "biomass",
               "径流式水电": ("hydro", "ror"), "库容式水电": ("hydro", "res"),
               "陆上风电": ("wind", "on"), "海上风电": ("wind", "off"),
               "光伏": ("pv", None), "光热": ("csp", None), "友好电站": ("fr", None)}

    def zone_cap(zone: dict, spec) -> float:
        """按装机类型定义汇总某分区的装机容量。"""
        seg, kind = spec if isinstance(spec, tuple) else (spec, None)
        if seg == "hydro":
            return sum(u["p_nom_wan_kw"] for u in zone.get("hydro", {}).get("units", [])
                       if u["type"] == kind)
        if seg == "wind":
            off = kind == "off"
            return sum(f["p_nom_wan_kw"] for f in zone.get("wind", {}).get("farms", [])
                       if ("海风" in f["uid"]) == off)
        if seg == "pv":
            return sum(f["p_nom_wan_kw"] for f in zone.get("pv", {}).get("farms", []))
        if seg == "csp":
            return sum(u["p_nom_wan_kw"] for u in zone.get("csp", {}).get("units", []))
        if seg == "fr":
            return sum(s["wind"]["p_nom_wan_kw"] + s["pv"]["p_nom_wan_kw"]
                       for s in zone.get("re_integrated", {}).get("stations", []))
        return sum(u["p_nom_wan_kw"] for u in zone.get(seg, {}).get("units", []))

    bottom = np.zeros(len(zones))
    xz = np.arange(len(zones))
    for k, name in enumerate(types):
        per_zone = np.array([zone_cap(z, seg_map[name]) for z in zones])
        ax_z.bar(xz, per_zone, width=0.5, bottom=bottom, color=_INPUT_COLORS[k],
                 label=name)
        bottom += per_zone
    ax_z.set_xticks(xz)
    ax_z.set_xticklabels([z["zone_id"] for z in zones])
    ax_z.set_ylabel("发电装机 / 万千瓦")
    ax_z.set_title("各省所属分区的设备构成")
    ax_z.legend(loc="upper center", bbox_to_anchor=(0.5, -0.10), ncol=6,
                fontsize=8, frameon=False)
    _style(ax_z)
    fig.suptitle(f"输入设备概览｜发电装机合计 {sum(caps):.2f} 万千瓦", fontsize=13)
    fig.tight_layout()
    saved.append(_save(fig, out_dir, "输入01_设备装机与分区"))

    # ── 二、储能配置与友好电站组成（输入02）──
    # 1. 五类储能的额定功率/能量/名义时长（氢储能能量按燃料电池等效电量折算）
    h2_units = units("hydrogen")
    storage_names = ["抽水蓄能", "独立电化学储能", "友好站储能", "氢储能", "压缩空气储能"]
    storage_p = [sum(u["p_nom_wan_kw"] for u in units("pumped_hydro")),
                 sum(u["power_wan_kw"] for u in units("battery")),
                 sum(s["battery"]["power_wan_kw"] for s in stations()),
                 sum(u["static"]["fuelcell_power_wan_kw"] for u in h2_units),
                 sum(u["power_wan_kw"] for u in units("caes"))]
    storage_e = [sum(u["energy_wan_kwh"] for u in units("pumped_hydro")),
                 sum(u["energy_wan_kwh"] for u in units("battery")),
                 sum(s["battery"]["energy_wan_kwh"] for s in stations()),
                 sum(u["static"]["tank_capacity_kg"]
                     * u["static"]["fuelcell_efficiency_kwh_per_kg"] / 1e4 for u in h2_units),
                 sum(u["energy_wan_kwh"] for u in units("caes"))]
    duration = [e / p if p > 0 else float("nan") for p, e in zip(storage_p, storage_e)]

    # 2. 四联图：功率、能量、时长、友好电站内部配置
    fig, axes = plt.subplots(2, 2, figsize=(14.5, 8.5))
    xs = np.arange(len(storage_names))
    storage_colors = [_INPUT_COLORS[i] for i in (5, 1, 10, 3, 8)]
    for ax, vals, unit, title in (
        (axes[0, 0], storage_p, "额定功率 / 万千瓦", "额定功率"),
        (axes[0, 1], storage_e, "额定能量容量 / 万千瓦时", "额定能量容量"),
        (axes[1, 0], duration, "名义容量时长 / 小时", "名义容量时长"),
    ):
        ax.bar(xs, [v if np.isfinite(v) else 0.0 for v in vals], width=0.6,
               color=storage_colors)
        for i, v in enumerate(vals):
            if np.isfinite(v):
                ax.text(i, v, f"{v:.2f}", ha="center", va="bottom", fontsize=9)
        ax.set_xticks(xs)
        ax.set_xticklabels(storage_names, fontsize=9)
        ax.set_ylabel(unit)
        ax.set_ylim(0, max(1.0, max(v for v in vals if np.isfinite(v))) * 1.2)
        ax.set_title(title)
        _style(ax)
    fr_cap = [sum(s["wind"]["p_nom_wan_kw"] for s in stations()),
              sum(s["pv"]["p_nom_wan_kw"] for s in stations()),
              sum(s["battery"]["power_wan_kw"] for s in stations())]
    ax_fr = axes[1, 1]
    ax_fr.bar(np.arange(3), fr_cap, width=0.6, color=(0.62, 0.43, 0.65))
    for i, v in enumerate(fr_cap):
        ax_fr.text(i, v, f"{v:.2f}", ha="center", va="bottom", fontsize=9)
    ax_fr.set_xticks(np.arange(3))
    ax_fr.set_xticklabels(["站内风电", "站内光伏", "站内储能"])
    ax_fr.set_ylabel("装机功率 / 万千瓦")
    ax_fr.set_title("友好电站内部配置（不并入普通风光储能）")
    _style(ax_fr)
    fig.suptitle("储能与友好电站配置｜名义时长为E/P，未扣SOC范围及效率", fontsize=13)
    fig.tight_layout()
    saved.append(_save(fig, out_dir, "输入02_储能与友好电站配置"))

    # ── 三、全年负荷和风光资源形态（输入03）──
    # 1. 负荷与四路风光可用功率（陆风/海风/光伏/友好站风光），净负荷=负荷−风光合计
    load = np.zeros(T)
    for z in zones:
        load += np.asarray(z["load"]["timeseries"]["p_load_wan_kw_t"][:T])
    renew = [np.zeros(T) for _ in range(4)]
    for f in farms("wind"):
        renew[0 if "海风" not in f["uid"] else 1] += np.asarray(f["timeseries"]["available_t"][:T])
    for f in farms("pv"):
        renew[2] += np.asarray(f["timeseries"]["available_t"][:T])
    for s in stations():
        renew[3] += (np.asarray(s["wind"]["available_t"][:T])
                     + np.asarray(s["pv"]["available_t"][:T]))
    net = load - sum(renew)

    # 2. 三联图：日均负荷与净负荷（顶行横跨）、月均风光堆叠、逐日逐时负荷热力图
    fig = plt.figure(figsize=(15.5, 9.5))
    gs_in3 = fig.add_gridspec(2, 2)
    ax_d = fig.add_subplot(gs_in3[0, :])
    ax_m = fig.add_subplot(gs_in3[1, 0])
    ax_h = fig.add_subplot(gs_in3[1, 1])
    day_index = _daily_index(dates)
    n_days = int(day_index[-1]) + 1
    hours = np.bincount(day_index, minlength=n_days).astype(float)
    day_x = np.arange(n_days)
    day_dates = [dates[0] + datetime.timedelta(days=d) for d in range(n_days)]
    ax_d.plot(day_x, np.bincount(day_index, weights=load) / hours,
              color="#2e4d66", lw=1.3, label="原始负荷")
    ax_d.plot(day_x, np.bincount(day_index, weights=net) / hours,
              color="#36917d", lw=1.3, label="扣除风光后的净负荷")
    ax_d.axhline(0, ls=":", color="#999999")
    _time_ticks(ax_d, day_dates, n=8, fmt="%m/%d")
    ax_d.set_ylabel("日平均功率 / 万千瓦")
    ax_d.set_title("全年日均负荷与净负荷（含友好站风光，不含储能调度）")
    ax_d.legend(frameon=False)
    _style(ax_d)
    month_index = np.array([d.month - 1 + 12 * (d.year - dates[0].year) for d in dates])
    n_months = int(month_index[-1]) + 1
    month_x = np.arange(n_months)
    bottom_m = np.zeros(n_months)
    month_hours = np.bincount(month_index, minlength=n_months).astype(float)
    renew_labels = ["陆风", "海风", "光伏", "友好站风光"]
    renew_colors = [_INPUT_COLORS[i] for i in (6, 7, 8, 10)]
    for j in range(4):
        monthly = np.bincount(month_index, weights=renew[j], minlength=n_months) / month_hours
        ax_m.bar(month_x, monthly, width=0.6, bottom=bottom_m, color=renew_colors[j],
                 label=renew_labels[j])
        bottom_m += monthly
    month_starts = [dates[0] + datetime.timedelta(days=30 * m) for m in range(n_months)]
    _time_ticks(ax_m, month_starts, n=8, fmt="%m月")
    ax_m.set_ylabel("月平均可用功率 / 万千瓦")
    ax_m.set_title("风光季节变化（可用功率，不是发电结果）")
    ax_m.legend(frameon=False)
    _style(ax_m)
    hour_grid = np.full((24, n_days), np.nan)
    for t in range(T):
        hour_grid[dates[t].hour, day_index[t]] = load[t]
    im = ax_h.imshow(hour_grid, aspect="auto", origin="lower", cmap="viridis")
    ax_h.set_yticks(np.arange(0, 24, 4))
    ax_h.set_ylabel("小时")
    _time_ticks(ax_h, day_dates, n=8, fmt="%m/%d")
    ax_h.set_title("全年逐日逐小时负荷")
    fig.colorbar(im, ax=ax_h, label="负荷 / 万千瓦")
    fig.suptitle(f"输入时序概览｜{dates[0]:%Y-%m-%d} 起 {T} 小时", fontsize=13)
    fig.tight_layout()
    saved.append(_save(fig, out_dir, "输入03_负荷与风光资源"))
    return saved
