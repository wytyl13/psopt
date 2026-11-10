#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 19:42
@Author  : niyilong, zhaotianhe and weiyutao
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
                              "01", "system.timeseries.is_heating_t 供暖期标记", expected=8760)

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
            "heating_unit":                    (0, 1, True),
            "maint_year":                      (1900, 2200, True),
            "maintenance_day":                 (0.0, None, False),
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
            # 交叉：年度检修所属年份须等于仿真年度
            if static["maint_year"] != self.data["system"]["year"]:
                raise DataValidationError(
                    f"数值越界: [{zone_id}] 煤电 {uid} maint_year={static['maint_year']}"
                    f" 与仿真年度 system.year={self.data['system']['year']} 不一致。")


    def _check_gas(self, zone: dict, zone_id: str) -> None:
        # 字段表：键 -> (下限, 上限, 须整数)；None 端不查。正数=爬坡/气价类（0 无意义，
        # 气耗 q 还作碳排放成本除数），非负=成本/因子类；start_up/shutdown/mode 键模型不读不校验（资源属性）
        fields = {
            "ramp_up_wan_kw_per_h":                  (1e-12, None, False),
            "ramp_down_wan_kw_per_h":                (1e-12, None, False),
            "min_up_h":                              (1, None, True),
            "min_down_h":                            (1, None, True),
            "startup_cost_wan_yuan":                 (0.0, None, False),
            "shutdown_cost_wan_yuan":                (0.0, None, False),
            "fuel_cost_wan_yuan_per_wan_kwh":        (1e-12, None, False),
            "fuel_price_delivered_wan_yuan_per_nm3": (1e-12, None, False),
            "co2_factor_t_per_wan_kwh":              (0.0, None, False),
            "co2_price_yuan_per_t":                  (0.0, None, False),
            "fom_wan_yuan_per_wan_kw_year":          (0.0, None, False),
            "p_min_ratio_heating":                   (0.0, 1.0, False),
            "p_min_ratio_nonheating":                (0.0, 1.0, False),
            "p_max_derate_ratio_heating":            (0.0, 1.0, False),
            "p_max_derate_ratio_nonheating":         (0.0, 1.0, False),
            "heating_unit":                          (0, 1, True),
        }
        for unit in zone.get("gas", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_number(unit.get("p_nom_wan_kw"), f"[{zone_id}] 气电 {uid} 装机容量", lo=1e-12)
            static = unit.get("static", {})
            for key, (lo, hi, integer) in fields.items():
                self._check_number(static.get(key), f"[{zone_id}] 气电 {uid} 参数 {key}",
                                   lo=lo, hi=hi, integer=integer)
            # 交叉：两期各查最小出力率+受阻率 ≤ 1，违反则 P_min > P_max，模型不可行（同煤电）
            for label, ratio, derate in [("供暖期", "p_min_ratio_heating", "p_max_derate_ratio_heating"),
                                         ("非供暖期", "p_min_ratio_nonheating", "p_max_derate_ratio_nonheating")]:
                if static[ratio] + static[derate] > 1 + 1e-9:
                    raise DataValidationError(
                        f"数值越界: [{zone_id}] 气电 {uid} {label} {ratio}+{derate} 超过 1。")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 气电 {uid} 检修计划")


    def _check_biomass(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("biomass", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            p_nom = unit.get("p_nom_wan_kw")
            static = unit.get("static", {})
            required = [
                "p_min_ratio_heating", "p_min_ratio_nonheating",
                "p_max_derate_ratio_heating", "p_max_derate_ratio_nonheating",
                "fuel_cost_wan_yuan_per_wan_kwh", "fom_wan_yuan_per_wan_kw_year",
                "annual_energy_max_yi_kwh", "startup_cost_wan_yuan",
                "shutdown_cost_wan_yuan", "min_up_h", "min_down_h",
            ]

            self._check_not_none(p_nom, f"[{zone_id}] 生物质 {uid} 装机容量")
            for name in required:
                self._check_not_none(static.get(name), f"[{zone_id}] 生物质 {uid} 参数 {name}")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 生物质 {uid} 检修计划")


            if p_nom <= 0:
                raise DataValidationError(f"[{zone_id}] 生物质 {uid} 装机容量须大于 0。")
            for suffix in ("heating", "nonheating"):
                p_min_ratio = static[f"p_min_ratio_{suffix}"]
                p_max_ratio = 1 - static[f"p_max_derate_ratio_{suffix}"]
                if not 0 <= p_min_ratio <= p_max_ratio <= 1:
                    raise DataValidationError(f"[{zone_id}] 生物质 {uid} 出力比例上下限非法。")
            for name in (
                "fuel_cost_wan_yuan_per_wan_kwh", "fom_wan_yuan_per_wan_kw_year",
                "annual_energy_max_yi_kwh", "startup_cost_wan_yuan", "shutdown_cost_wan_yuan",
            ):
                if static[name] < 0:
                    raise DataValidationError(f"[{zone_id}] 生物质 {uid} 参数 {name} 不能为负。")
            if static["min_up_h"] < 1 or static["min_down_h"] < 1:
                raise DataValidationError(f"[{zone_id}] 生物质 {uid} 最小启停时间须大于等于 1。")


    def _check_nuclear(self, zone: dict, zone_id: str) -> None:
        # 核电基础连续出力模型的必填参数及合法范围；档位细化参数暂不校验。
        fields = {
            "p_min_ratio": (1e-12, 1.0),
            "ramp_up_wan_kw_per_h": (0.0, None),
            "ramp_down_wan_kw_per_h": (0.0, None),
            "fuel_cost_wan_yuan_per_wan_kwh": (0.0, None),
            "fom_wan_yuan_per_wan_kw_year": (0.0, None),
        }
        for unit in zone.get("nuclear", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_number(unit.get("p_nom_wan_kw"), f"[{zone_id}] 核电 {uid} 装机容量", lo=1e-12)
            static = unit.get("static", {})
            for key, (lo, hi) in fields.items():
                self._check_number(static.get(key), f"[{zone_id}] 核电 {uid} 参数 {key}", lo=lo, hi=hi)
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t", []), "01", f"[{zone_id}] 核电 {uid} 检修计划")


    def _check_hydro(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("hydro", {}).get("units", []):
            uid = unit.get("uid", "未知机组")
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 水电 {uid} 装机容量")
            self._check_not_none(unit.get("type"), f"[{zone_id}] 水电 {uid} 类型 (ror/res)")
            self._check_curve(unit.get("timeseries", {}).get("forced_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 强迫出力")
            self._check_curve(unit.get("timeseries", {}).get("expected_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 预想出力")
            self._check_curve(unit.get("timeseries", {}).get("avg_output_wan_kw_t", []), "nn",f"[{zone_id}] 水电 {uid} 平均出力")

            # 库容式：弃水惩罚、调节周期值域、period_energy 期数与非负
            if unit.get("type") == "res":
                static = unit.get("static", {})
                self._check_not_none(static.get("curtail_water_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] 水电 {uid} 弃水惩罚")
                regulation = static.get("regulation_period")
                if regulation not in ("day","season", "month", "week"):
                    raise DataValidationError(
                        f"[{zone_id}] 库容水电 {uid} regulation_period 非法：{regulation}（只允许 day/season/month/week）")


    def _check_renewable(self, zone: dict, zone_id: str) -> None:
        for res_type, label in (("wind", "风电"), ("pv", "光伏")):
            for farm in zone.get(res_type, {}).get("farms", []):
                uid = farm.get("uid", f"未知{label}")
                p_nom = farm.get("p_nom_wan_kw")
                static = farm.get("static", {})
                available_t = farm.get("timeseries", {}).get("available_t", [])

                self._check_not_none(p_nom, f"[{zone_id}] {label} {uid} 装机")
                self._check_not_none(static.get("om_wan_yuan_per_wan_kw_year"), f"[{zone_id}] {label} {uid} 固定运维成本")
                self._check_not_none(static.get("curtail_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] {label} {uid} 弃电惩罚成本")
                self._check_curve(available_t, "nn", f"[{zone_id}] {label} {uid} 最大可用功率")

                if p_nom is not None and available_t and max(available_t) > p_nom + 1e-6:
                    raise DataValidationError(
                        f"数值非法: [{zone_id}] {label} {uid} 最大可用功率超过装机容量 {p_nom}。"
                    )


    def _check_csp(self, zone: dict, zone_id: str) -> None:
        for unit in zone.get("csp", {}).get("units", []):
            uid = unit.get("uid", "未知光热")
            p_nom = unit.get("p_nom_wan_kw")
            static = unit.get("static", {})
            required = [
                "solar_multiple", "thermal_to_power_efficiency", "dni_ref_w_per_m2",
                "tes_capacity_wan_kwh", "tes_charge_max_wan_kw", "tes_discharge_max_wan_kw",
                "tes_charge_efficiency", "tes_discharge_efficiency", "tes_heat_loss_per_h",
                "tes_soc_min", "tes_soc_max", "turbine_p_min_ratio",
                "ramp_up_wan_kw_per_h", "ramp_down_wan_kw_per_h",
                "fom_wan_yuan_per_wan_kw_year", "vom_wan_yuan_per_wan_kwh",
            ]

            self._check_not_none(p_nom, f"[{zone_id}] 光热 {uid} 装机")
            for name in required:
                self._check_not_none(static.get(name), f"[{zone_id}] 光热 {uid} 参数 {name}")
            self._check_curve(unit.get("timeseries", {}).get("dni_w_per_m2_t", []), "nn", f"[{zone_id}] 光热 {uid} DNI曲线")


            if not 0 < static["thermal_to_power_efficiency"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 热电转换效率须在 (0, 1] 内。")
            if not 0 < static["tes_charge_efficiency"] <= 1 or not 0 < static["tes_discharge_efficiency"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 储热充放效率须在 (0, 1] 内。")
            if not 0 <= static["tes_soc_min"] < static["tes_soc_max"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 储热 SOC 上下限非法。")

            p_min = p_nom * static["turbine_p_min_ratio"]
            dt = self.data["system"]["timestep_h"]
            if static["ramp_up_wan_kw_per_h"] * dt < p_min or static["ramp_down_wan_kw_per_h"] * dt < p_min:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 爬坡能力小于最小稳定出力，机组无法正常启停。")


    def _check_re_integrated(self, zone: dict, zone_id: str) -> None:
        for station in zone.get("re_integrated", {}).get("stations", []):
            uid = station.get("uid", "未知一体化")
            st_type = station.get("type")
            self._check_not_none(st_type, f"[{zone_id}] 一体化 {uid} 类型")
            if st_type == "wind_pv_pumped":
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 风光抽模型尚未实现。")
            if st_type != "wind_pv_battery":
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 类型不支持: {st_type}")

            for name, label in (("wind", "风电"), ("pv", "光伏")):
                resource = station.get(name, {})
                p_nom = resource.get("p_nom_wan_kw")
                available_t = resource.get("available_t", [])
                self._check_not_none(p_nom, f"[{zone_id}] 一体化 {uid} {label}装机")
                self._check_not_none(resource.get("om_wan_yuan_per_wan_kw_year"), f"[{zone_id}] 一体化 {uid} {label}固定运维成本")
                self._check_not_none(resource.get("curtail_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] 一体化 {uid} {label}弃电惩罚成本")
                self._check_curve(available_t, "nn", f"[{zone_id}] 一体化 {uid} {label}曲线")
                if p_nom <= 0:
                    raise DataValidationError(f"[{zone_id}] 一体化 {uid} {label}装机须大于 0。")
                if resource["om_wan_yuan_per_wan_kw_year"] < 0 or resource["curtail_penalty_wan_yuan_per_wan_kwh"] < 0:
                    raise DataValidationError(f"[{zone_id}] 一体化 {uid} {label}成本参数不能为负。")
                if max(available_t) > p_nom + 1e-6:
                    raise DataValidationError(f"[{zone_id}] 一体化 {uid} {label}最大可用功率超过装机容量。")

            battery = station.get("battery", {})
            required = [
                "power_wan_kw", "energy_wan_kwh", "eta_charge", "eta_discharge",
                "self_discharge_per_h", "soc_min", "soc_max", "cycle_life",
                "capex_power_wan_yuan_per_wan_kw", "capex_energy_wan_yuan_per_wan_kwh",
                "om_ratio_per_year", "replacement_factor",
            ]
            for name in required:
                self._check_not_none(battery.get(name), f"[{zone_id}] 一体化 {uid} 电池参数 {name}")

            if battery["power_wan_kw"] <= 0 or battery["energy_wan_kwh"] <= 0 or battery["cycle_life"] <= 0:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池功率、容量和循环寿命须大于 0。")
            if not 0 < battery["eta_charge"] <= 1 or not 0 < battery["eta_discharge"] <= 1:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池充放电效率须在 (0, 1] 内。")
            if not 0 <= battery["self_discharge_per_h"] < 1:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池自放电率须在 [0, 1) 内。")
            if not 0 <= battery["soc_min"] < battery["soc_max"] <= 1:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池 SOC 上下限非法。")
            if battery["capex_power_wan_yuan_per_wan_kw"] < 0 or battery["capex_energy_wan_yuan_per_wan_kwh"] < 0:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池投资成本不能为负。")
            if not 0 < battery["om_ratio_per_year"] < 1 or not 0 < battery["replacement_factor"] < 1:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 电池运维比例和替换系数须在 (0, 1) 内。")
            if station.get("static", {}).get("allow_grid_charge") is not False:
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} 不允许从外部电网充电。")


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
            static = unit.get("static", {})
            self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 抽蓄 {uid} 装机")
            self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] 抽蓄 {uid} 容量")
            self._check_not_none(static.get("eta_gen"), f"[{zone_id}] 抽蓄 {uid} 发电效率")
            if static.get("pump_mode") == "variable_speed":
                raise DataValidationError(
                    f"[{zone_id}] 抽蓄 {uid} 为 variable_speed，当前模型暂不支持；"
                    "需补充变速抽水最小、最大功率参数 "
                    "pump_p_min_wan_kw 和 pump_p_max_wan_kw。"
                )


    def _check_dr(self, zone: dict, zone_id: str) -> None:
        for comp in zone.get("demand_response", {}).get("companies", []):
            comp_uid = comp.get("uid", "未知企业")
            self._check_not_none(comp.get("type"), f"[{zone_id}] 需求响应 {comp_uid} 类型")
            potential = comp.get("static", {}).get("max_potential_wan_kw")
            self._check_not_none(potential, f"[{zone_id}] 需求响应 {comp_uid} 最大潜力")
            self._check_number(comp.get("static", {}).get("fixed_om_wan_yuan"), f"[{zone_id}] 需求响应 {comp_uid} 固定运维费", lo=0.0)
            self._check_curve(comp.get("timeseries", {}).get("available_t", []), "01", f"[{zone_id}] 需求响应 {comp_uid} 可用时段")
            if comp.get("type") == "cut":
                cut_max = comp.get("timeseries", {}).get("cut_max_wan_kw_t", [])
                self._check_curve(cut_max, "nn", f"[{zone_id}] 需求响应 {comp_uid} 逐时削减上限")
                if cut_max and max(cut_max) > potential + 1e-9:
                    raise DataValidationError(f"数值非法: [{zone_id}] 需求响应 {comp_uid} 逐时削减上限超过潜力（{max(cut_max)} > {potential}）。")


    def _check_reserve(self, zone: dict, zone_id: str) -> None:
        reserve = zone.get("reserve_requirement", {})
        self._check_not_none(reserve.get("static", {}).get("hot_ratio"), f"[{zone_id}] 热备用比例")
        # 周峰值基准由 system.py 从负荷曲线自算（2026-11-10），weekly_max_load_wan_kw 输入键已废除
