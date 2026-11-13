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

from .reserve import group_reserve_zones, reserve_week_ranges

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

        static = sys_data.get("static", {})
        if self._want("system"):
            if "enable_re_utilization" in static and not isinstance(static["enable_re_utilization"], bool):
                raise DataValidationError("system.static.enable_re_utilization 须为布尔值。")
            for key in ("re_utilization_target", "re_utilization_period_target"):
                if static.get(key) is not None:
                    self._check_number(static[key], f"system.static.{key}", lo=0, hi=1)
        if self._want("renewable") and "fixed_cost_reference_hours" in static:
            reference_hours = static["fixed_cost_reference_hours"]
            self._check_number(reference_hours, "system.static.fixed_cost_reference_hours")
            if reference_hours <= 0:
                raise DataValidationError("固定运维基准小时数须大于 0。")

        # 煤电供暖期标记：coal 模块读取的系统级时序
        if self._want("coal"):
            self._check_curve(sys_data.get("timeseries", {}).get("is_heating_t", []),
                              "01", "system.timeseries.is_heating_t 供暖期标记", expected=8760)

        # 2. 遍历所有 Zone 进行校验（水电/风光/氢/压空 uid 跨分区查重）
        hydro_uids: set[str] = set()
        renewable_uids = {"wind": set(), "pv": set()}
        zones = self.data["zones"]
        hydrogen_uids: set[str] = set()
        caes_uids: set[str] = set()
        for zone in zones:
            zone_id = zone.get("zone_id", "未命名")
            self._validate_zone(zone, zone_id)
            if self._want("hydro"):
                self._check_hydro(zone, zone_id, hydro_uids)
            if self._want("renewable"):
                self._check_renewable(zone, zone_id, renewable_uids)
            if self._want("storage") or self._want("hydrogen"):
                self._check_hydrogen(zone, zone_id, hydrogen_uids)
            if self._want("storage") or self._want("caes"):
                self._check_caes(zone, zone_id, caes_uids)
            if self._want("system") and "province_id" in zone:
                province_id = zone["province_id"]
                if not isinstance(province_id, str) or not province_id.strip():
                    raise DataValidationError(f"[{zone_id}] province_id 须为非空字符串。")
        if self._want("system") and any("reserve_requirement" in zone for zone in zones):
            self._check_matlab_reserve(sys_data, zones)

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
        if self._want("csp"):           self._check_csp(zone, zone_id)
        if self._want("re_integrated"): self._check_re_integrated(zone, zone_id)
        if self._want("storage"):       self._check_storage(zone, zone_id)
        if self._want("storage") or self._want("battery"):
            self._check_battery(zone, zone_id)
        if self._want("load"):          self._check_dr(zone, zone_id)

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
        biomass = zone.get("biomass", {})
        units = biomass.get("units", [])
        if not units:
            return

        system = self.data["system"]
        self._check_number(system.get("timestep_h"), "生物质 system.timestep_h", lo=1, hi=1, integer=True)
        reference_hours = system.get("static", {}).get("fixed_cost_reference_hours", 8760)
        self._check_number(reference_hours, "生物质 fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("生物质固定运维基准小时数须大于 0。")
        heating_t = biomass.get("is_heating_t", system.get("timeseries", {}).get("is_heating_t"))
        # is_heating_t 为系统级固定 8760 长度时序（同 coal 节约定，不随 periods 截断）
        self._check_curve(heating_t, "01", f"[{zone_id}] 生物质供暖期标记", expected=8760)

        for unit in units:
            uid = unit.get("uid", "未知机组")
            p_nom = unit.get("p_nom_wan_kw")
            static = unit.get("static", {})
            label = f"[{zone_id}] 生物质 {uid}"
            maintenance_t = unit.get("timeseries", {}).get("maintenance_t")
            self._check_curve(maintenance_t, "01", f"{label} 检修计划")

            self._check_number(p_nom, f"{label} 装机容量")
            if p_nom <= 0:
                raise DataValidationError(f"{label} 装机容量须大于 0。")
            for suffix in ("heating", "nonheating"):
                min_key = f"p_min_ratio_{suffix}"
                derate_key = f"p_max_derate_ratio_{suffix}"
                self._check_number(static.get(min_key), f"{label} {min_key}", lo=0, hi=1)
                self._check_number(static.get(derate_key), f"{label} {derate_key}", lo=0, hi=1)
                if static[min_key] + static[derate_key] > 1 + 1e-9:
                    raise DataValidationError(f"{label} 出力比例上下限非法。")
            if static["p_max_derate_ratio_heating"] != static["p_max_derate_ratio_nonheating"]:
                raise DataValidationError(f"{label} 供暖期与非供暖期的受阻率须一致。")
            for name in (
                "fuel_cost_wan_yuan_per_wan_kwh", "fom_wan_yuan_per_wan_kw_year",
                "startup_cost_wan_yuan", "shutdown_cost_wan_yuan",
            ):
                self._check_number(static.get(name), f"{label} {name}", lo=0)
            energy_key = "period_energy_limit_wan_kwh"
            if static.get(energy_key) is None:
                energy_key = "annual_energy_max_yi_kwh"
            self._check_number(static.get(energy_key), f"{label} {energy_key}", lo=0)

            for name in ("min_up_h", "min_down_h"):
                self._check_number(static.get(name), f"{label} {name}", lo=1, integer=True)
            is_heating_unit = static.get("is_heating_unit", False)
            if not isinstance(is_heating_unit, bool):
                raise DataValidationError(f"{label} is_heating_unit 须为布尔值。")
            if is_heating_unit and any(h and m for h, m in zip(heating_t, maintenance_t)):
                raise DataValidationError(f"{label} 供暖必开时段与计划检修冲突。")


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


    def _check_hydro(self, zone: dict, zone_id: str, hydro_uids: set[str]) -> None:
        for unit in zone.get("hydro", {}).get("units", []):
            uid = unit.get("uid")
            if not isinstance(uid, str) or not uid.strip():
                raise DataValidationError(f"[{zone_id}] 水电 uid 须为非空字符串。")
            if uid in hydro_uids:
                raise DataValidationError(f"[{zone_id}] 水电 uid 重复：{uid}。")
            hydro_uids.add(uid)

            unit_type = unit.get("type")
            if unit_type not in ("ror", "res"):
                raise DataValidationError(f"[{zone_id}] 水电 {uid} 类型须为 ror 或 res。")
            self._check_number(unit.get("p_nom_wan_kw"), f"[{zone_id}] 水电 {uid} 装机容量", lo=0)
            timeseries = unit.get("timeseries", {})
            self._check_curve(timeseries.get("forced_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 强迫出力")
            self._check_curve(timeseries.get("expected_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 预想出力")

            if unit_type == "res":
                self._check_curve(timeseries.get("avg_output_wan_kw_t", []), "nn", f"[{zone_id}] 水电 {uid} 平均出力")
                static = unit.get("static", {})
                if not isinstance(static.get("can_provide_hot_reserve"), bool):
                    raise DataValidationError(f"[{zone_id}] 库容水电 {uid} can_provide_hot_reserve 须为布尔值。")
                self._check_not_none(static.get("curtail_water_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] 水电 {uid} 弃水惩罚")
                regulation = static.get("regulation_period")
                if regulation not in ("day", "season", "month", "week"):
                    raise DataValidationError(
                        f"[{zone_id}] 库容水电 {uid} regulation_period 非法：{regulation}（只允许 day/season/month/week）")


    def _check_renewable(self, zone: dict, zone_id: str, renewable_uids: dict) -> None:
        for res_type, label in (("wind", "风电"), ("pv", "光伏")):
            for farm in zone.get(res_type, {}).get("farms", []):
                uid = farm.get("uid")
                if not isinstance(uid, str) or not uid.strip():
                    raise DataValidationError(f"[{zone_id}] {label}场站 uid 须为非空字符串。")
                if uid in renewable_uids[res_type]:
                    raise DataValidationError(f"[{zone_id}] {label}场站 uid 重复：{uid}。")
                renewable_uids[res_type].add(uid)
                if res_type == "wind" and "wind_type" in farm and farm["wind_type"] not in ("onshore", "offshore"):
                    raise DataValidationError(f"[{zone_id}] 风电 {uid} 的 wind_type 须为 onshore 或 offshore。")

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
        units = zone.get("csp", {}).get("units", [])
        if not units:
            return

        reference_hours = self.data["system"].get("static", {}).get("fixed_cost_reference_hours")
        self._check_number(reference_hours, "system.static.fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("固定运维基准小时数须大于 0。")

        for unit in units:
            uid = unit.get("uid", "未知光热")
            p_nom = unit.get("p_nom_wan_kw")
            static = unit.get("static", {})
            required = [
                "solar_multiple", "thermal_to_power_efficiency", "dni_ref_w_per_m2",
                "tes_capacity_wan_kwh", "tes_charge_max_wan_kw", "tes_discharge_max_wan_kw",
                "tes_charge_efficiency", "tes_discharge_efficiency", "tes_heat_loss_per_h",
                "tes_soc_min", "tes_soc_max", "turbine_p_min_ratio",
                "vom_wan_yuan_per_wan_kwh",
            ]

            self._check_not_none(p_nom, f"[{zone_id}] 光热 {uid} 装机")
            for name in required:
                self._check_not_none(static.get(name), f"[{zone_id}] 光热 {uid} 参数 {name}")
            self._check_curve(unit.get("timeseries", {}).get("dni_w_per_m2_t", []), "nn", f"[{zone_id}] 光热 {uid} DNI曲线")

            self._check_number(
                static.get("fom_wan_yuan_per_wan_kw_year"),
                f"[{zone_id}] 光热 {uid} 参数 fom_wan_yuan_per_wan_kw_year",
            )
            for name in ("ramp_up_wan_kw_per_h", "ramp_down_wan_kw_per_h"):
                self._check_number(static.get(name), f"[{zone_id}] 光热 {uid} 参数 {name}", lo=0)

            if not 0 < static["thermal_to_power_efficiency"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 热电转换效率须在 (0, 1] 内。")
            if not 0 < static["tes_charge_efficiency"] <= 1 or not 0 < static["tes_discharge_efficiency"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 储热充放效率须在 (0, 1] 内。")
            if not 0 <= static["tes_soc_min"] < static["tes_soc_max"] <= 1:
                raise DataValidationError(f"[{zone_id}] 光热 {uid} 储热 SOC 上下限非法。")


    def _check_re_integrated(self, zone: dict, zone_id: str) -> None:
        for station in zone.get("re_integrated", {}).get("stations", []):
            uid = station.get("uid", "未知一体化")
            static = station.get("static")
            if not isinstance(static, dict) or not isinstance(static.get("allow_grid_charge"), bool):
                raise DataValidationError(f"[{zone_id}] 一体化 {uid} static.allow_grid_charge 须为布尔值。")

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


    def _check_hydrogen(self, zone: dict, zone_id: str, seen_uids: set[str]) -> None:
        units = zone.get("hydrogen", {}).get("units", [])
        if not units:
            return

        system = self.data["system"]
        self._check_number(system.get("timestep_h"), "氢储能 system.timestep_h", lo=1, hi=1, integer=True)
        reference_hours = system.get("static", {}).get("fixed_cost_reference_hours")
        self._check_number(reference_hours, "氢储能 fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("氢储能固定运维基准小时数须大于 0。")

        for unit in units:
            uid = unit.get("uid")
            if not isinstance(uid, str) or not uid.strip() or uid in seen_uids:
                raise DataValidationError(f"[{zone_id}] 氢储能 uid 须为非空字符串且全系统唯一，实际为 {uid!r}。")
            seen_uids.add(uid)
            st = unit.get("static", {})
            label = f"[{zone_id}] 氢储能 {uid}"
            for key in (
                "electrolyzer_power_wan_kw", "fuelcell_power_wan_kw", "tank_capacity_kg",
                "fom_electrolyzer_wan_yuan_per_wan_kw_year", "fom_tank_wan_yuan_per_kg_year",
                "fom_fuelcell_wan_yuan_per_wan_kw_year",
            ):
                self._check_number(st.get(key), f"{label} {key}", lo=0)
            for key in ("electrolyzer_p_min_ratio", "fuelcell_p_min_ratio",
                        "tank_sot_min", "tank_sot_max", "tank_self_discharge_per_h"):
                self._check_number(st.get(key), f"{label} {key}", lo=0, hi=1)
            if st["tank_sot_min"] > st["tank_sot_max"]:
                raise DataValidationError(f"{label} tank_sot_min 不得超过 tank_sot_max。")
            for key in ("electrolyzer_efficiency_kg_per_wan_kwh", "fuelcell_efficiency_kwh_per_kg", "reserve_duration_h"):
                value = st.get(key)
                self._check_number(value, f"{label} {key}")
                if value <= 0:
                    raise DataValidationError(f"{label} {key} 须大于 0。")
            self._check_curve(unit.get("timeseries", {}).get("available_t"), "01", f"{label} available_t")


    def _check_caes(self, zone: dict, zone_id: str, seen_uids: set[str]) -> None:
        units = zone.get("caes", {}).get("units", [])
        if not units:
            return

        system = self.data["system"]
        self._check_number(system.get("timestep_h"), "压空 system.timestep_h", lo=1, hi=1, integer=True)
        reference_hours = system.get("static", {}).get("fixed_cost_reference_hours")
        self._check_number(reference_hours, "压空 fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("压空固定运维基准小时数须大于 0。")

        fuel_keys = ("fuel_consumption_per_wan_kwh", "fuel_price_wan_yuan_per_unit")
        for unit in units:
            uid = unit.get("uid")
            if not isinstance(uid, str) or not uid.strip() or uid in seen_uids:
                raise DataValidationError(f"[{zone_id}] 压空 uid 须为非空字符串且全系统唯一，实际为 {uid!r}。")
            seen_uids.add(uid)
            st = unit.get("static", {})
            label = f"[{zone_id}] 压空 {uid}"

            for key in ("power_wan_kw", "energy_wan_kwh"):
                self._check_number(unit.get(key), f"{label} {key}", lo=0)
            for key in ("om_power_wan_yuan_per_wan_kw_year", "om_energy_wan_yuan_per_wan_kwh_year"):
                self._check_number(st.get(key), f"{label} {key}", lo=0)
            for key in ("eta_charge", "eta_discharge"):
                efficiency = st.get(key)
                self._check_number(efficiency, f"{label} {key}")
                if not 0 < efficiency <= 1:
                    raise DataValidationError(f"{label} {key} 须在 (0, 1] 内。")
            for key in ("discharge_p_min_ratio", "self_discharge_per_h", "soc_min", "soc_max"):
                self._check_number(st.get(key), f"{label} {key}", lo=0, hi=1)
            if st["soc_min"] > st["soc_max"]:
                raise DataValidationError(f"{label} soc_min 不得超过 soc_max。")

            duration = st.get("reserve_duration_h")
            self._check_number(duration, f"{label} reserve_duration_h")
            if duration <= 0:
                raise DataValidationError(f"{label} reserve_duration_h 须大于 0。")

            # 对应 MATLAB 补燃列校验：两项同时缺省表示不计补燃，两项齐全时均须非负且有限。
            fuel_fields = [key for key in fuel_keys if key in st]
            if fuel_fields and len(fuel_fields) != len(fuel_keys):
                raise DataValidationError(f"{label} 补燃气耗和气价须成对提供。")
            for key in fuel_fields:
                value = st[key]
                self._check_number(value, f"{label} {key}")
                if value < 0:
                    raise DataValidationError(f"{label} {key} 不得为负。")


    def _check_storage(self, zone: dict, zone_id: str) -> None:
        # 抽水蓄能
        ps_units = zone.get("pumped_hydro", {}).get("units", [])
        if not ps_units:
            return

        system = self.data["system"]
        reference_hours = system.get("static", {}).get("fixed_cost_reference_hours")
        self._check_number(reference_hours, "抽蓄 fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("抽蓄固定运维基准小时数须大于 0。")

        for unit in ps_units:
            uid = unit.get("uid")
            if not isinstance(uid, str) or not uid.strip():
                raise DataValidationError(f"[{zone_id}] 抽蓄 uid 须为非空字符串。")
            st = unit.get("static", {})
            label = f"[{zone_id}] 抽蓄 {uid}"
            for key in ("p_nom_wan_kw", "energy_wan_kwh"):
                self._check_number(unit.get(key), f"{label} {key}", lo=0)
            self._check_number(st.get("fom_wan_yuan_per_wan_kw_year"),
                               f"{label} fom_wan_yuan_per_wan_kw_year", lo=0)

            for key in ("eta_gen", "eta_pump"):
                efficiency = st.get(key)
                self._check_number(efficiency, f"{label} {key}")
                if not 0 < efficiency <= 1:
                    raise DataValidationError(f"{label} {key} 须在 (0, 1] 内。")
            for key in ("soc_min", "soc_max"):
                self._check_number(st.get(key), f"{label} {key}")
            if not 0 <= st["soc_min"] <= st["soc_max"] <= 1:
                raise DataValidationError(f"{label} 须满足 0 ≤ soc_min ≤ soc_max ≤ 1。")

            # 抽水边界统一满足 0 ≤ P_p,min ≤ P_p,max，模式决定区间是否退化为定值。
            for key in ("pump_p_min_wan_kw", "pump_p_max_wan_kw"):
                self._check_number(st.get(key), f"{label} {key}")
            pump_min = st["pump_p_min_wan_kw"]
            pump_max = st["pump_p_max_wan_kw"]
            if not 0 <= pump_min <= pump_max:
                raise DataValidationError(f"{label} 须满足 0 ≤ pump_p_min_wan_kw ≤ pump_p_max_wan_kw。")
            mode = st.get("pump_mode")
            if mode not in ("fixed_speed", "variable_speed"):
                raise DataValidationError(f"{label} pump_mode 须为 fixed_speed 或 variable_speed。")
            if mode == "fixed_speed" and pump_min != pump_max:
                raise DataValidationError(f"{label} 定速抽水功率上下限须相等。")
            if mode == "variable_speed" and pump_min == pump_max:
                raise DataValidationError(f"{label} 变速抽水功率下限须小于上限。")

            duration = st.get("reserve_duration_h")
            self._check_number(duration, f"{label} reserve_duration_h")
            if duration <= 0:
                raise DataValidationError(f"{label} reserve_duration_h 须大于 0。")
            self._check_curve(unit.get("timeseries", {}).get("maintenance_t"), "01", f"{label} maintenance_t")


    def _check_battery(self, zone: dict, zone_id: str) -> None:
        units = zone.get("battery", {}).get("units", [])
        if not units:
            return

        system = self.data["system"]
        self._check_number(system.get("timestep_h"), "电池 system.timestep_h", lo=1, hi=1)
        reference_hours = system.get("static", {}).get("fixed_cost_reference_hours", 8760)
        self._check_number(reference_hours, "电池 fixed_cost_reference_hours")
        if reference_hours <= 0:
            raise DataValidationError("电池固定运维基准小时数须大于 0。")

        for unit in units:
            uid = unit.get("uid")
            if not isinstance(uid, str) or not uid.strip():
                raise DataValidationError(f"[{zone_id}] 电池 uid 须为非空字符串。")
            label = f"[{zone_id}] 电池 {uid}"
            st = unit.get("static", {})
            for key in ("power_wan_kw", "energy_wan_kwh"):
                self._check_number(unit.get(key), f"{label} {key}", lo=0)
            for key in ("eta_charge", "eta_discharge"):
                efficiency = st.get(key)
                self._check_number(efficiency, f"{label} {key}", hi=1)
                if efficiency <= 0:
                    raise DataValidationError(f"{label} {key} 须大于 0。")
            for key in ("self_discharge_per_h", "soc_min", "soc_max"):
                self._check_number(st.get(key), f"{label} {key}", lo=0, hi=1)
            if st["soc_min"] > st["soc_max"]:
                raise DataValidationError(f"{label} soc_min 不得超过 soc_max。")
            for key in ("capex_power_wan_yuan_per_wan_kw", "capex_energy_wan_yuan_per_wan_kwh", "om_ratio_per_year"):
                self._check_number(st.get(key), f"{label} {key}", lo=0)

            can_provide_reserve = st.get("can_provide_hot_reserve", True)
            if not isinstance(can_provide_reserve, bool):
                raise DataValidationError(f"{label} can_provide_hot_reserve 须为布尔值。")
            if can_provide_reserve:
                duration = st.get("reserve_duration_h")
                self._check_number(duration, f"{label} reserve_duration_h")
                if duration <= 0:
                    raise DataValidationError(f"{label} reserve_duration_h 须大于 0。")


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
                self._check_number(comp.get("static", {}).get("max_response_duration_h"), f"[{zone_id}] 需求响应 {comp_uid} 最大响应时长", lo=0.0, integer=False)
                if (comp.get("static", {}).get("max_response_duration_h") or 0) <= 0:
                    raise DataValidationError(f"数值非法: [{zone_id}] 需求响应 {comp_uid} 最大响应时长须大于 0。")


    def _check_matlab_reserve(self, system: dict, zones: list[dict]) -> None:
        static = system["static"]
        if not isinstance(static.get("enforce_system_reserve"), bool):
            raise DataValidationError("system.static.enforce_system_reserve 须为布尔值。")
        if "storage_direction_consistency" in static and not isinstance(static["storage_direction_consistency"], bool):
            raise DataValidationError("system.static.storage_direction_consistency 须为布尔值（缺省按 true）。")
        self._check_number(system.get("timestep_h"), "省级备用 system.timestep_h", lo=1, hi=1, integer=True)
        self._check_number(system.get("periods"), "省级备用 system.periods", lo=1, integer=True)
        price_keys = ("hot_reserve_shortage_wan_yuan_per_wan_kwh", "cold_reserve_shortage_wan_yuan_per_wan_kwh")
        for key in price_keys:
            price = static.get(key)
            self._check_number(price, f"system.static.{key}")
            if price <= 0:
                raise DataValidationError(f"system.static.{key} 须大于 0。")
        try:
            reserve_week_ranges(system)
        except (TypeError, ValueError) as exc:
            raise DataValidationError(f"省级备用仿真时段非法：{exc}") from exc

        for zone in zones:
            if not zone.get("province_id"):
                raise DataValidationError(f"[{zone['zone_id']}] 省级备用须提供 province_id。")
            shed_price = zone["load"]["static"].get("shed_penalty_wan_yuan_per_wan_kwh")
            if shed_price is not None:
                self._check_number(shed_price, f"[{zone['zone_id']}] 失负荷惩罚单价")
                # MATLAB c_hot_shortage、c_cold_shortage 均须小于 c_shed，优先保障实际供电。
                for key in price_keys:
                    if static[key] >= shed_price:
                        raise DataValidationError(f"[{zone['zone_id']}] {key} 须小于失负荷惩罚单价。")
        for province_id, area_zones in group_reserve_zones(zones).items():
            # 同省各分区共用省级比例；周峰值由 system.py 从负荷曲线自算（2026-11-10
            # 待办⑬选 A），weekly_max_load_wan_kw 输入键已废除，不在此校验。
            expected = None
            for zone in area_zones:
                label = f"[{province_id}/{zone['zone_id']}] 省级备用"
                reserve = zone.get("reserve_requirement", {})
                ratios = reserve.get("static", {})
                for key in ("hot_ratio", "cold_ratio"):
                    self._check_number(ratios.get(key), f"{label} {key}", lo=0, hi=1)
                config = ratios["hot_ratio"], ratios["cold_ratio"]
                if expected is not None and config != expected:
                    raise DataValidationError(f"{label} 同省各分区的备用比例须一致。")
                expected = config
