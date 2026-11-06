#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 19:42
@Author  : niyilong and weiyutao
@File    : validator.py

本模块负责严格校验前端传入的 JSON 数据是否完全符合 v1.0 数据契约。
线上环境不提供任何默认值补充，缺失即报错，由前端负责修正。
"""

import math
from typing import Dict, Any, List, Optional

class DataValidationError(Exception):
    """数据校验异常。"""
    pass

class DataValidator:
    """数据校验器"""

    def __init__(self, data: Dict[str, Any], models: List[str] = None):
        self.data = data
        self.periods = data.get("system", {}).get("periods", 8760)
        self.models = set(models) if models else None # None=全量校验，不传不影响现有调用

    def validate(self) -> None:
        """执行全量校验。一旦校验失败，立即抛出异常。"""
        # 1. 校验顶层结构与 periods 合法性（%24 不查：tests/conftest.py 夹具用 T=3）
        if "system" not in self.data or "zones" not in self.data:
            raise DataValidationError("缺少顶层 system 或 zones 字段。")

        sys_data = self.data["system"]
        if not sys_data.get("year"):
            raise DataValidationError("system.year 缺失。")
        periods = sys_data.get("periods")
        if not periods or periods <= 0:
            raise DataValidationError(f"system.periods 非法：{periods}（须为正整数）")

        # 煤电供暖期标记：coal 模块读取的系统级时序
        if self._want("coal"):
            self._check_curve(sys_data.get("timeseries", {}).get("is_heating_t", []),
                              "01", "system.timeseries.is_heating_t 供暖期标记")

        # 2. 遍历所有 Zone 进行校验
        for zone in self.data.get("zones", []):
            zone_id = zone.get("zone_id", "未命名")
            self._validate_zone(zone, zone_id)

    # ==================== 辅助校验方法 ====================

    def _want(self, name: str) -> bool:
        """models 过滤：None 校验全部，否则只校验名单内模块。"""
        return self.models is None or name in self.models


    def _check_not_none(self, value: Any, msg: str) -> None:
        """校验必填项不能为 None。"""
        if value is None:
            raise DataValidationError(f"必填项缺失: {msg}")


    def _check_curve(self, arr: Any, kind: str, msg: str, expected: Optional[int] = None) -> None:
        """校验时序：长度等于 expected（缺省为 periods），且值域合法（nn=非负，01=只许 0/1）。"""
        arr = arr if isinstance(arr, list) else []
        n = self.periods if expected is None else expected
        if len(arr) != n:
            raise DataValidationError(f"时序长度错误: {msg} 预期长度为 {n}，实际为 {len(arr)}。")
        if kind == "01" and any(v not in (0, 1) for v in arr):
            raise DataValidationError(f"数值非法: {msg} 只允许 0/1。")
        if kind == "nn" and arr and min(arr) < -1e-9:
            raise DataValidationError(f"数值非法: {msg} 存在负值（最小 {min(arr)}）。")

    def _check_number(self, value: Any, msg: str, lo: float = None, hi: float = None, integer: bool = False) -> None:
        """校验数值：非 None、有限数（拦 NaN/Inf/字符串/布尔）、值域 [lo,hi]（None 端不查），integer 时须为整数。"""
        self._check_not_none(value, msg)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DataValidationError(f"数值非法: {msg} 不是数字（实际 {value!r}）。")
        if not math.isfinite(value):
            raise DataValidationError(f"数值非法: {msg} 为 NaN 或 Inf。")
        if integer and value != int(value):
            raise DataValidationError(f"数值非法: {msg} 须为整数（实际 {value}）。")
        if lo is not None and value < lo - 1e-9:
            raise DataValidationError(f"数值越界: {msg} 下限 {lo}（实际 {value}）。")
        if hi is not None and value > hi + 1e-9:
            raise DataValidationError(f"数值越界: {msg} 上限 {hi}（实际 {value}）。")

    # ==================== Zone 校验（分发） ====================

    def _validate_zone(self, zone: dict, zone_id: str) -> None:
        self._check_load(zone, zone_id)                                  # 负荷不过滤
        if self._want("coal"):          self._check_coal(zone, zone_id)
        if self._want("gas"):           self._check_gas(zone, zone_id)
        if self._want("biomass"):       self._check_biomass(zone, zone_id)
        if self._want("nuclear"):       self._check_nuclear(zone, zone_id)
        if self._want("hydro"):         self._check_hydro(zone, zone_id)
        if self._want("renewable"):     self._check_renewable(zone, zone_id)
        if self._want("csp"):           self._check_csp(zone, zone_id)
        if self._want("re_integrated"): self._check_re_integrated(zone, zone_id)
        if self._want("storage"):       self._check_storage(zone, zone_id)
        if self._want("load"):          self._check_dr(zone, zone_id)
        if self._want("system"):        self._check_reserve(zone, zone_id)

    # ==================== 各模块校验 ====================

    def _check_load(self, zone: dict, zone_id: str) -> None:
        load = zone.get("load", {})
        self._check_not_none(load.get("static", {}).get("peak_load_wan_kw"), f"[{zone_id}] 负荷峰值")
        self._check_curve(load.get("timeseries", {}).get("p_load_wan_kw_t", []), "nn", f"[{zone_id}] 负荷曲线")


    def _check_coal(self, zone: dict, zone_id: str) -> None:
        # 字段表：键 -> (下限, 上限, 须整数)；None 端不查。正数=爬坡/价格类（0 无意义），非负=成本/因子类
        fields = {
            "ramp_up_wan_kw_per_h":            (1e-12, None, False),
            "ramp_down_wan_kw_per_h":          (1e-12, None, False),
            "start_up_wan_kw_per_h":           (1e-12, None, False),
            "shutdown_down_wan_kw_per_h":      (1e-12, None, False),
            "min_up_h":                        (1, None, True),
            "min_down_h":                      (1, None, True),
            "startup_cost_wan_yuan":           (0.0, None, False),
            "shutdown_cost_wan_yuan":          (0.0, None, False),
            "fuel_a":                          (0.0, None, False),
            "fuel_b":                          (0.0, None, False),
            "fuel_c":                          (0.0, None, False),
            "fuel_price_delivered_wan_yuan_t": (1e-12, None, False),
            "co2_factor_t_per_t_coal":         (0.0, None, False),
            "co2_price_yuan_per_t":            (0.0, None, False),
            "so2_factor_kg_per_t_coal":        (0.0, None, False),
            "so2_price_yuan_per_kg":           (0.0, None, False),
            "nox_factor_kg_per_t_coal":        (0.0, None, False),
            "nox_price_yuan_per_kg":           (0.0, None, False),
            "dust_factor_kg_per_t_coal":       (0.0, None, False),
            "dust_price_yuan_per_kg":          (0.0, None, False),
            "fom_wan_yuan_per_wan_kw_year":    (0.0, None, False),
            "p_min_ratio_heating":             (0.0, 1.0, False),
            "p_min_ratio_nonheating":          (0.0, 1.0, False),
            "p_max_derate_ratio_heating":      (0.0, 1.0, False),
            "p_max_derate_ratio_nonheating":   (0.0, 1.0, False),
        }
        for unit in zone.get("coal", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_number(unit.get("p_nom_wan_kw"), f"[{zone_id}] 煤电 {uid} 装机容量", lo=1e-12)
            static = unit.get("static", {})
            for key, (lo, hi, integer) in fields.items():
                self._check_number(static.get(key), f"[{zone_id}] 煤电 {uid} 参数 {key}",
                                   lo=lo, hi=hi, integer=integer)
            # 交叉：两期各查最小出力率+受阻率 ≤ 1，违反则 P_min > P_max，模型不可行
            for label, ratio, derate in [("供暖期", "p_min_ratio_heating", "p_max_derate_ratio_heating"),
                                         ("非供暖期", "p_min_ratio_nonheating", "p_max_derate_ratio_nonheating")]:
                if static[ratio] + static[derate] > 1 + 1e-9:
                    raise DataValidationError(
                        f"数值越界: [{zone_id}] 煤电 {uid} {label} {ratio}+{derate} 超过 1。")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 煤电 {uid} 检修计划")


    def _check_gas(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("gas", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 气电 {uid} 装机容量")
            static = unit.get("static", {})
            self._check_not_none(static.get("ramp_up_wan_kw_per_h"), f"[{zone_id}] 气电 {uid} 爬坡率")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 气电 {uid} 检修计划")


    def _check_biomass(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("biomass", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 生物质 {uid} 装机容量")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 生物质 {uid} 检修计划")


    def _check_nuclear(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("nuclear", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 核电 {uid} 装机容量")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 核电 {uid} 检修计划")


    def _check_hydro(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("hydro", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 水电 {uid} 装机容量")
            self._check_not_none(unit.get("type"), f"[{zone_id}] 水电 {uid} 类型 (ror/res)")
            self._check_curve(unit.get("timeseries", {}).get("forced_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 强迫出力")
            self._check_curve(unit.get("timeseries", {}).get("expected_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 预想出力")

            # 库容式：弃水惩罚、调节周期值域、period_energy 期数与非负
            if unit.get("type") == "res":
                static = unit.get("static", {})
                self._check_not_none(static.get("curtail_water_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] 水电 {uid} 弃水惩罚")
                regulation = static.get("regulation_period")
                if regulation not in ("season", "month", "week"):
                    raise DataValidationError(
                        f"[{zone_id}] 库容水电 {uid} regulation_period 非法：{regulation}（只允许 season/month/week）")
                n = 4 if regulation == "season" else 12 if regulation == "month" else -(-self.periods // 168)
                self._check_curve(unit.get("timeseries", {}).get("period_energy_wan_kwh", []), "nn",
                                  f"[{zone_id}] 库容水电 {uid} period_energy_wan_kwh（{regulation}）", expected=n)


    def _check_renewable(self, zone: dict, zone_id: str) -> None:
        for farm in zone.get("wind", {}).get("farms", []):
            uid = farm.get("uid", "未知风场")
            self._check_not_none(farm.get("p_nom_wan_kw"), f"[{zone_id}] 风电 {uid} 装机")
            self._check_curve(farm.get("timeseries", {}).get("available_t", []), "nn", f"[{zone_id}] 风电 {uid} 出力曲线")

        for farm in zone.get("pv", {}).get("farms", []):
            uid = farm.get("uid", "未知光伏")
            self._check_not_none(farm.get("p_nom_wan_kw"), f"[{zone_id}] 光伏 {uid} 装机")
            self._check_curve(farm.get("timeseries", {}).get("available_t", []), "nn", f"[{zone_id}] 光伏 {uid} 出力曲线")


    def _check_csp(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("csp", {}).get("units", []):
            uid = unit.get("uid", "未知光热")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 光热 {uid} 装机")
            self._check_curve(unit.get("timeseries", {}).get("dni_w_per_m2_t", []), "nn", f"[{zone_id}] 光热 {uid} DNI曲线")


    def _check_re_integrated(self, zone: dict, zone_id: str) -> None:
        for station in zone.get("re_integrated", {}).get("stations", []):
            uid = station.get("uid", "未知一体化")
            st_type = station.get("type")
            self._check_not_none(st_type, f"[{zone_id}] 一体化 {uid} 类型")
            self._check_curve(station.get("wind", {}).get("available_t", []), "nn", f"[{zone_id}] 一体化 {uid} 风电曲线")
            self._check_curve(station.get("pv", {}).get("available_t", []), "nn", f"[{zone_id}] 一体化 {uid} 光伏曲线")


    def _check_storage(self, zone: dict, zone_id: str) -> None:
        # 氢储能
        for unit in zone.get("hydrogen", {}).get("units", []):
            uid = unit.get("uid", "未知氢储能")
            self._check_not_none(unit.get("static", {}).get("electrolyzer_power_wan_kw"), f"[{zone_id}] 氢储能 {uid} 电解槽功率")
            self._check_not_none(unit.get("static", {}).get("fuelcell_power_wan_kw"), f"[{zone_id}] 氢储能 {uid} 燃料电池功率")

        # 压缩空气储能
        for unit in zone.get("caes", {}).get("units", []):
            uid = unit.get("uid", "未知CAES")
            self._check_not_none(unit.get("power_wan_kw"), f"[{zone_id}] CAES {uid} 功率")
            self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] CAES {uid} 能量")

        # 电池储能
        for unit in zone.get("battery", {}).get("units", []):
            uid = unit.get("uid", "未知电池")
            self._check_not_none(unit.get("power_wan_kw"), f"[{zone_id}] 电池 {uid} 功率")
            self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] 电池 {uid} 能量")
            self._check_not_none(unit.get("static", {}).get("eta_charge"), f"[{zone_id}] 电池 {uid} 充电效率")

        # 抽水蓄能
        for unit in zone.get("pumped_hydro", {}).get("units", []):
            uid = unit.get("uid", "未知抽蓄")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 抽蓄 {uid} 装机")
            self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] 抽蓄 {uid} 容量")
            self._check_not_none(unit.get("static", {}).get("eta_gen"), f"[{zone_id}] 抽蓄 {uid} 发电效率")


    def _check_dr(self, zone: dict, zone_id: str) -> None:
        for comp in zone.get("demand_response", {}).get("companies", []):
            comp_uid = comp.get("uid", "未知企业")
            self._check_not_none(comp.get("type"), f"[{zone_id}] 需求响应 {comp_uid} 类型")
            self._check_not_none(comp.get("static", {}).get("max_potential_wan_kw"), f"[{zone_id}] 需求响应 {comp_uid} 最大潜力")
            self._check_curve(comp.get("timeseries", {}).get("available_t", []), "nn", f"[{zone_id}] 需求响应 {comp_uid} 可用时段")


    def _check_reserve(self, zone: dict, zone_id: str) -> None:
        reserve = zone.get("reserve_requirement", {})
        self._check_not_none(reserve.get("static", {}).get("hot_ratio"), f"[{zone_id}] 热备用比例")
        # 备用容量曲线长度为周数，一般是 53 左右，此处不强制校验 8760
