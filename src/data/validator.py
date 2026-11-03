# src/psopt/data/validator.py
"""
本模块负责严格校验前端传入的 JSON 数据是否完全符合 v1.0 数据契约。
线上环境不提供任何默认值补充，缺失即报错，由前端负责修正。
"""

from typing import Dict, Any, List
from .contract import SystemData

class DataValidationError(Exception):
    """数据校验异常。"""
    pass

class DataValidator:
    """数据校验器。"""

    def __init__(self, data: Dict[str, Any], models: List[str] = None):
        self.data = data
        self.required_hours = data.get("system", {}).get("periods", 8760)
        self.periods = self.required_hours
        self.models = set(models) if models else None # None=全量校验，不传不影响现有调用

    def validate(self) -> None:
        """执行全量校验。一旦校验失败，立即抛出异常。"""
        # 1. 校验顶层结构
        if "system" not in self.data or "zones" not in self.data:
            raise DataValidationError("缺少顶层 system 或 zones 字段。")
        
        sys_year = self.data["system"].get("year")
        if not sys_year:
            raise DataValidationError("system.year 缺失。")

        # 2. 遍历所有 Zone 进行校验
        for zone in self.data.get("zones", []):
            zone_id = zone.get("zone_id", "未命名")
            self._validate_zone(zone, zone_id)

    # ==================== 辅助校验方法 ====================

    def _check_not_none(self, value: Any, msg: str):
        """校验必填项不能为 None。"""
        if value is None:
            raise DataValidationError(f"必填项缺失: {msg}")

    def _check_timeseries_len(self, arr: List[Any], msg: str):
        """校验时序数组长度是否与 periods 一致。"""
        if len(arr) != self.periods:
            raise DataValidationError(f"时序长度错误: {msg} 预期长度为 {self.periods}，实际为 {len(arr)}。")


    def _want(self, name: str) -> bool:
        """models 过滤：None 校验全部，否则只校验名单内模块。"""
        return self.models is None or name in self.models

    # ==================== Zone 校验 ====================

    def _validate_zone(self, zone: dict, zone_id: str):
        # --- 负荷 ---
        load = zone.get("load", {})
        self._check_not_none(load.get("static", {}).get("peak_load_wan_kw"), f"[{zone_id}] 负荷峰值")
        self._check_timeseries_len(load.get("timeseries", {}).get("p_load_wan_kw_t", []), f"[{zone_id}] 负荷曲线")

        # --- 煤电 ---
        if self._want("coal"):
            for unit in zone.get("coal", {}).get("units", []):
                uid = unit.get("uid", "未知机组")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 煤电 {uid} 装机容量")
                static = unit.get("static", {})
                # 校验关键必填参数
                for param in ["ramp_up_wan_kw_per_h", "min_up_h", "p_min_ratio_nonheating", "fuel_b"]:
                    self._check_not_none(static.get(param), f"[{zone_id}] 煤电 {uid} 参数 {param}")
                self._check_timeseries_len(unit.get("timeseries", {}).get("maintenance_t", []), f"[{zone_id}] 煤电 {uid} 检修计划")

        # --- 气电 ---
        if self._want("gas"):
            for unit in zone.get("gas", {}).get("units", []):
                uid = unit.get("uid", "未知机组")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 气电 {uid} 装机容量")
                static = unit.get("static", {})
                self._check_not_none(static.get("ramp_up_wan_kw_per_h"), f"[{zone_id}] 气电 {uid} 爬坡率")
                self._check_timeseries_len(unit.get("timeseries", {}).get("maintenance_t", []), f"[{zone_id}] 气电 {uid} 检修计划")

        # --- 生物质 ---
        if self._want("biomass"):
            for unit in zone.get("biomass", {}).get("units", []):
                uid = unit.get("uid", "未知机组")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 生物质 {uid} 装机容量")
                self._check_timeseries_len(unit.get("timeseries", {}).get("maintenance_t", []), f"[{zone_id}] 生物质 {uid} 检修计划")

        # --- 核电 ---
        if self._want("nuclear"):
            for unit in zone.get("nuclear", {}).get("units", []):
                uid = unit.get("uid", "未知机组")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 核电 {uid} 装机容量")
                self._check_timeseries_len(unit.get("timeseries", {}).get("maintenance_t", []), f"[{zone_id}] 核电 {uid} 检修计划")

        # --- 常规水电 ---
        if self._want("hydro"):
            for unit in zone.get("hydro", {}).get("units", []):
                uid = unit.get("uid", "未知机组")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 水电 {uid} 装机容量")
                self._check_not_none(unit.get("type"), f"[{zone_id}] 水电 {uid} 类型 (ror/res)")
                self._check_timeseries_len(unit.get("timeseries", {}).get("forced_output_wan_kw_t", []), f"[{zone_id}] 水电 {uid} 强迫出力")
                self._check_timeseries_len(unit.get("timeseries", {}).get("expected_output_wan_kw_t", []), f"[{zone_id}] 水电 {uid} 预想出力")

                if unit.get("type") == "res":
                    self._check_not_none(unit.get("static", {}).get("curtail_water_penalty_wan_yuan_per_wan_kwh"), f"[{zone_id}] 水电 {uid} 弃水惩罚")
                    if len(unit.get("timeseries", {}).get("period_energy_wan_kwh", [])) == 0:
                        raise DataValidationError(f"[{zone_id}] 库容水电 {uid} 缺少 period_energy_wan_kwh 数组。")

        # --- 风电 ---
        if self._want("renewable"):
            for farm in zone.get("wind", {}).get("farms", []):
                uid = farm.get("uid", "未知风场")
                self._check_not_none(farm.get("p_nom_wan_kw"), f"[{zone_id}] 风电 {uid} 装机")
                self._check_timeseries_len(farm.get("timeseries", {}).get("available_pu_t", []), f"[{zone_id}] 风电 {uid} 出力曲线")

        # --- 光伏 ---
        if self._want("renewable"):
            for farm in zone.get("pv", {}).get("farms", []):
                uid = farm.get("uid", "未知光伏")
                self._check_not_none(farm.get("p_nom_wan_kw"), f"[{zone_id}] 光伏 {uid} 装机")
                self._check_timeseries_len(farm.get("timeseries", {}).get("available_pu_t", []), f"[{zone_id}] 光伏 {uid} 出力曲线")

        # --- 光热 ---
        if self._want("csp"):
            for unit in zone.get("csp", {}).get("units", []):
                uid = unit.get("uid", "未知光热")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 光热 {uid} 装机")
                self._check_timeseries_len(unit.get("timeseries", {}).get("dni_w_per_m2_t", []), f"[{zone_id}] 光热 {uid} DNI曲线")

        # --- 新能源一体化 ---
        if self._want("re_integrated"):
            for station in zone.get("re_integrated", {}).get("stations", []):
                uid = station.get("uid", "未知一体化")
                st_type = station.get("type")
                self._check_not_none(st_type, f"[{zone_id}] 一体化 {uid} 类型")
                self._check_timeseries_len(station.get("wind", {}).get("available_pu_t", []), f"[{zone_id}] 一体化 {uid} 风电曲线")
                self._check_timeseries_len(station.get("pv", {}).get("available_pu_t", []), f"[{zone_id}] 一体化 {uid} 光伏曲线")

        # --- 氢储能 ---
        if self._want("storage"):
            for unit in zone.get("hydrogen", {}).get("units", []):
                uid = unit.get("uid", "未知氢储能")
                self._check_not_none(unit.get("static", {}).get("electrolyzer_power_wan_kw"), f"[{zone_id}] 氢储能 {uid} 电解槽功率")
                self._check_not_none(unit.get("static", {}).get("fuelcell_power_wan_kw"), f"[{zone_id}] 氢储能 {uid} 燃料电池功率")

        # --- 压缩空气储能 ---
        if self._want("storage"):
            for unit in zone.get("caes", {}).get("units", []):
                uid = unit.get("uid", "未知CAES")
                self._check_not_none(unit.get("power_wan_kw"), f"[{zone_id}] CAES {uid} 功率")
                self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] CAES {uid} 能量")

        # --- 电池储能 ---
        if self._want("storage"):
            for unit in zone.get("battery", {}).get("units", []):
                uid = unit.get("uid", "未知电池")
                self._check_not_none(unit.get("power_wan_kw"), f"[{zone_id}] 电池 {uid} 功率")
                self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] 电池 {uid} 能量")
                self._check_not_none(unit.get("static", {}).get("eta_charge"), f"[{zone_id}] 电池 {uid} 充电效率")

        # --- 抽水蓄能 ---
        if self._want("storage"):
            for unit in zone.get("pumped_hydro", {}).get("units", []):
                uid = unit.get("uid", "未知抽蓄")
                self._check_not_none(unit.get("p_nom_wan_kw"), f"[{zone_id}] 抽蓄 {uid} 装机")
                self._check_not_none(unit.get("energy_wan_kwh"), f"[{zone_id}] 抽蓄 {uid} 容量")
                self._check_not_none(unit.get("static", {}).get("eta_gen"), f"[{zone_id}] 抽蓄 {uid} 发电效率")

        # --- 需求响应 ---
        if self._want("load"):
            for comp in zone.get("demand_response", {}).get("companies", []):
                comp_uid = comp.get("uid", "未知企业")
                self._check_not_none(comp.get("type"), f"[{zone_id}] 需求响应 {comp_uid} 类型")
                self._check_not_none(comp.get("static", {}).get("max_potential_wan_kw"), f"[{zone_id}] 需求响应 {comp_uid} 最大潜力")
                self._check_timeseries_len(comp.get("timeseries", {}).get("available_t", []), f"[{zone_id}] 需求响应 {comp_uid} 可用时段")

        # --- 备用需求 ---
        if self._want("system"):
            reserve = zone.get("reserve_requirement", {})
            self._check_not_none(reserve.get("static", {}).get("hot_ratio"), f"[{zone_id}] 热备用比例")
            # 备用容量曲线长度为周数，一般是 53 左右，此处不强制校验 8760
