# src/psopt/data/contract.py
"""
本模块定义了数据契约的 TypedDict 类型。
完全对应 psopt_data_v1.0.jsonc 结构。
用于 IDE 静态类型检查和开发提示，运行时无任何实例化开销。
"""

from typing import TypedDict, List, Optional, Dict, Any

# ==================== 系统级 ====================

class SystemStatic(TypedDict):
    co2_emission_cap_t: Optional[float]             # 碳排放总量约束（吨）
    re_utilization_target: Optional[float]          # 新能源利用率目标（如 0.95）
    inter_export_penalty_wan_yuan_per_wan_kwh: Optional[float]  # 省间互济净送出惩罚单价（channels 非空时必填，2026-11-11 同步方案 #7a）
    shed_peak_penalty_wan_yuan_per_wan_kw: Optional[float]  # 切负荷省级峰值惩罚单价（万元/万千瓦；MATLAB shedPeakCost÷1e4；缺省或0=关闭，2026-11-13）
    shed_ramp_cost_ratio: Optional[float]           # 切负荷相邻时段变化惩罚：占切负荷电量单价的倍数（MATLAB shedRampCostRatio；缺省或0=关闭，2026-11-13）
    shed_zone_cost_ratio: Optional[float]           # 切负荷省内分区分摊惩罚：占切负荷电量单价的倍数（MATLAB shedZoneCostRatio；缺省或0=关闭，2026-11-13）
    discount_rate: Optional[float]                  # 折现率（仅 LCOE 统计用，2026-11-12 输入对齐）
    reserve_week_peaks_wan_kw: Optional[Dict[str, List[float]]]  # 派生台账：省级逐时周峰值（完整自然周口径，loader 挂载非输入，2026-11-12 对齐 MATLAB L814-825）

class SystemTimeseries(TypedDict):
    is_heating_t: List[int]                         # 供暖期标记（0/1），海南全0

class SystemMeta(TypedDict):
    name: str                                       # 系统名称
    year: int                                       # 目标年份
    timestep_h: int                                 # 时间步长（h）
    periods: int                                    # 调度周期数（如 8760）
    static: SystemStatic
    timeseries: SystemTimeseries

# ==================== 负荷 ====================

class LoadStatic(TypedDict):
    peak_load_wan_kw: Optional[float]               # 最大负荷（万千瓦）
    annual_energy_yi_kwh: Optional[float]           # 年用电量（亿千瓦时）
    security_min_wan_kw: Optional[float]            # 保安开机（万千瓦）
    shed_penalty_wan_yuan_per_wan_kwh: Optional[float] # 失负荷惩罚成本（万元/万千瓦时）
    max_shed_ratio: Optional[float]                 # 最大失负荷比例

class LoadTimeseries(TypedDict):
    p_load_wan_kw_t: List[float]                    # 8760点负荷（万千瓦）

class Load(TypedDict):
    static: LoadStatic
    timeseries: LoadTimeseries

# ==================== 常规水电 ====================

class HydroUnitStatic(TypedDict):
    fom_wan_yuan_per_wan_kw_year: Optional[float]   # 固定运维（万元/万千瓦·年）
    regulation_period: Optional[str]                # 调节周期：season / month / week（仅 res）
    curtail_water_penalty_wan_yuan_per_wan_kwh: Optional[float] # 弃水惩罚（仅 res）
    can_provide_hot_reserve: Optional[bool]         # 是否可提供热备用
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class HydroUnitTimeseries(TypedDict):
    forced_output_wan_kw_t: List[float]             # 强迫出力（8760）
    expected_output_wan_kw_t: List[float]           # 预想出力（8760）
    maintenance_t: List[int]                        # 检修停机标记（8760）
    period_energy_wan_kwh: List[float]              # 各调节周期可发电量（仅 res）

class HydroUnit(TypedDict):
    uid: str
    type: str                                       # "ror"（径流式） 或 "res"（库容式）
    p_nom_wan_kw: Optional[float]                   # 装机容量（万千瓦）
    static: HydroUnitStatic
    timeseries: HydroUnitTimeseries

# ==================== 煤电 ====================

class CoalUnitStatic(TypedDict):
    ramp_up_wan_kw_per_h: Optional[float]
    ramp_down_wan_kw_per_h: Optional[float]
    startup_cost_wan_yuan: Optional[float]
    shutdown_cost_wan_yuan: Optional[float]
    min_up_h: Optional[float]
    min_down_h: Optional[float]
    fuel_a: Optional[float]
    fuel_b: Optional[float]
    fuel_c: Optional[float]
    co2_factor_t_per_wan_kwh: Optional[float]
    co2_price_yuan_per_t: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    so2_factor_kg_per_wan_kwh: Optional[float]
    nox_factor_kg_per_wan_kwh: Optional[float]
    dust_factor_kg_per_wan_kwh: Optional[float]
    so2_price_yuan_per_kg: Optional[float]
    nox_price_yuan_per_kg: Optional[float]
    dust_price_yuan_per_kg: Optional[float]
    p_min_ratio_heating: Optional[float]
    p_min_ratio_nonheating: Optional[float]
    p_max_derate_ratio_heating: Optional[float]
    p_max_derate_ratio_nonheating: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class CoalUnitTimeseries(TypedDict):
    maintenance_t: List[int]

class CoalUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: CoalUnitStatic
    timeseries: CoalUnitTimeseries

# ==================== 气电 ====================

class GasUnitStatic(TypedDict):
    ramp_up_wan_kw_per_h: Optional[float]
    ramp_down_wan_kw_per_h: Optional[float]
    startup_cost_wan_yuan: Optional[float]
    shutdown_cost_wan_yuan: Optional[float]
    min_up_h: Optional[float]
    min_down_h: Optional[float]
    fuel_cost_wan_yuan_per_wan_kwh: Optional[float]
    co2_factor_t_per_wan_kwh: Optional[float]
    co2_price_yuan_per_t: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    mode: Optional[str]                             # "启停调峰" 或 "常规"
    p_min_ratio_heating: Optional[float]
    p_min_ratio_nonheating: Optional[float]
    p_max_derate_ratio_heating: Optional[float]
    p_max_derate_ratio_nonheating: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class GasUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: GasUnitStatic
    timeseries: Dict[str, List[int]]                # maintenance_t

# ==================== 生物质 ====================

class BiomassUnitStatic(TypedDict):
    p_min_ratio: Optional[float]
    p_max_derate_ratio: Optional[float]
    fuel_cost_wan_yuan_per_wan_kwh: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    annual_energy_max_yi_kwh: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class BiomassUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: BiomassUnitStatic
    timeseries: Dict[str, List[int]]                # maintenance_t

# ==================== 核电 ====================

class NuclearUnitStatic(TypedDict):
    p_min_ratio: Optional[float]
    ramp_up_wan_kw_per_h: Optional[float]
    ramp_down_wan_kw_per_h: Optional[float]
    fuel_cost_wan_yuan_per_wan_kwh: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class NuclearUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: NuclearUnitStatic
    timeseries: Dict[str, List[int]]                # maintenance_t

# ==================== 风电与光伏 ====================

class RenewableFarmStatic(TypedDict):
    om_wan_yuan_per_wan_kw_year: Optional[float]
    curtail_penalty_wan_yuan_per_wan_kwh: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class RenewableFarmTimeseries(TypedDict):
    available_pu_t: List[float]                     # 标幺可用出力（0~1）

class RenewableFarm(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: RenewableFarmStatic
    timeseries: RenewableFarmTimeseries

# ==================== 光热 ====================

class CspUnitStatic(TypedDict):
    solar_multiple: Optional[float]
    collector_efficiency: Optional[float]
    thermal_to_power_efficiency: Optional[float]
    dni_ref_w_per_m2: Optional[float]
    tes_capacity_wan_kwh: Optional[float]
    tes_charge_max_wan_kw: Optional[float]
    tes_discharge_max_wan_kw: Optional[float]
    tes_charge_efficiency: Optional[float]
    tes_discharge_efficiency: Optional[float]
    tes_heat_loss_per_h: Optional[float]
    tes_soc_min: Optional[float]
    tes_soc_max: Optional[float]
    turbine_p_min_ratio: Optional[float]
    ramp_up_wan_kw_per_h: Optional[float]
    ramp_down_wan_kw_per_h: Optional[float]
    startup_cost_wan_yuan: Optional[float]
    shutdown_cost_wan_yuan: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    vom_wan_yuan_per_wan_kwh: Optional[float]
    curtail_heat_penalty_wan_yuan_per_wan_kwh: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class CspUnitTimeseries(TypedDict):
    dni_w_per_m2_t: List[float]
    maintenance_t: List[int]

class CspUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    static: CspUnitStatic
    timeseries: CspUnitTimeseries

# ==================== 新能源一体化 ====================

class ReIntegratedStation(TypedDict):
    uid: str
    type: str                                       # "wind_pv_battery" 或 "wind_pv_pumped"
    wind: dict                                      # 内含 p_nom_wan_kw, static, timeseries
    pv: dict                                        # 内含 p_nom_wan_kw, static, timeseries
    battery: dict                                   # 内含 power_wan_kw, energy_wan_kwh, static
    pumped_hydro: dict                              # 内含 p_nom_wan_kw, energy_wan_kwh, static
    static: dict                                    # 内含 grid_export_max_wan_kw, allow_grid_charge 预留，当前模型未使用。
    timeseries: Dict[str, List[int]]                # maintenance_t

# ==================== 氢储能 ====================

class HydrogenUnitStatic(TypedDict):
    electrolyzer_power_wan_kw: Optional[float]
    electrolyzer_p_min_ratio: Optional[float]
    electrolyzer_efficiency_kg_per_wan_kwh: Optional[float]
    tank_capacity_kg: Optional[float]
    tank_sot_min: Optional[float]
    tank_sot_max: Optional[float]
    tank_self_discharge_per_h: Optional[float]
    fuelcell_power_wan_kw: Optional[float]
    fuelcell_efficiency_kwh_per_kg: Optional[float]
    fom_electrolyzer_wan_yuan_per_wan_kw_year: Optional[float]
    fom_tank_wan_yuan_per_kg_year: Optional[float]
    fom_fuelcell_wan_yuan_per_wan_kw_year: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class HydrogenUnit(TypedDict):
    uid: str
    static: HydrogenUnitStatic
    timeseries: Dict[str, List[int]]                # available_t

# ==================== 压缩空气储能 ====================

class CaesUnitStatic(TypedDict):
    eta_charge: Optional[float]
    eta_discharge: Optional[float]
    soc_min: Optional[float]
    soc_max: Optional[float]
    om_power_wan_yuan_per_wan_kw_year: Optional[float]
    om_energy_wan_yuan_per_wan_kwh_year: Optional[float]
    vom_charge_wan_yuan_per_wan_kwh: Optional[float]
    vom_discharge_wan_yuan_per_wan_kwh: Optional[float]
    fuel_consumption_per_wan_kwh: Optional[float]
    fuel_price_wan_yuan_per_unit: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class CaesUnit(TypedDict):
    uid: str
    power_wan_kw: Optional[float]
    energy_wan_kwh: Optional[float]
    static: CaesUnitStatic
    timeseries: Dict[str, List[int]]                # available_t

# ==================== 电池储能 ====================

class BatteryUnitStatic(TypedDict):
    eta_charge: Optional[float]
    eta_discharge: Optional[float]
    self_discharge_per_h: Optional[float]
    soc_min: Optional[float]
    soc_max: Optional[float]
    cycle_life: Optional[float]
    capex_power_wan_yuan_per_wan_kw: Optional[float]
    capex_energy_wan_yuan_per_wan_kwh: Optional[float]
    om_ratio_per_year: Optional[float]
    replacement_factor: Optional[float]
    can_provide_hot_reserve: Optional[bool]
    reserve_duration_h: Optional[float]
    om_power_wan_yuan_per_wan_kw_year: Optional[float]
    om_energy_wan_yuan_per_wan_kwh_year: Optional[float]
    lifetime_years: Optional[float]                 # 日历寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐；投资见 capex_power/energy 两键）

class BatteryUnit(TypedDict):
    uid: str
    power_wan_kw: Optional[float]
    energy_wan_kwh: Optional[float]
    static: BatteryUnitStatic
    timeseries: Dict[str, List[int]]                # available_t

# ==================== 抽水蓄能 ====================

class PumpedHydroUnitStatic(TypedDict):
    eta_gen: Optional[float]
    eta_pump: Optional[float]
    soc_min: Optional[float]
    soc_max: Optional[float]
    fom_wan_yuan_per_wan_kw_year: Optional[float]
    pump_mode: Optional[str]                        # "fixed_speed" 或 "variable_speed"
    pump_p_min_ratio: Optional[float]
    inv_cost_wan_yuan_per_wan_kw: Optional[float]   # 单位投资（万元/万千瓦，LCOE 用；Excel INV_COST÷1e4，2026-11-12 输入对齐）
    lifetime_years: Optional[float]                 # 寿命（年，LCOE 用；Excel LIFETIME，2026-11-12 输入对齐）

class PumpedHydroUnit(TypedDict):
    uid: str
    p_nom_wan_kw: Optional[float]
    energy_wan_kwh: Optional[float]
    static: PumpedHydroUnitStatic
    timeseries: Dict[str, List[int]]                # maintenance_t

# ==================== 需求响应 ====================

class DemandResponseCompanyStatic(TypedDict):
    max_potential_wan_kw: Optional[float]
    min_response_duration_h: Optional[float]
    max_response_duration_h: Optional[float]
    cost_wan_yuan_per_wan_kwh: Optional[float]
    fixed_om_wan_yuan: Optional[float]
    max_shift_window_h: Optional[float]             # 仅 shift 类型
    annual_cut_max_yi_kwh: Optional[float]          # 仅 cut 类型
    daily_cut_max_yi_kwh: Optional[float]           # 仅 cut 类型

class DemandResponseCompany(TypedDict):
    uid: str
    type: str                                       # "shift" 或 "cut"
    static: DemandResponseCompanyStatic
    timeseries: Dict[str, List[int]]                # available_t

# ==================== 备用需求 ====================

class ReserveRequirementStatic(TypedDict):
    hot_ratio: Optional[float]
    cold_ratio: Optional[float]
    # basis 已删（2026-11-10）：周峰值基准由代码从负荷曲线 p_load_wan_kw_t 逐周取 max 自算（MATLAB L814-821）

class ReserveRequirement(TypedDict):
    static: ReserveRequirementStatic

# ==================== Zone 与系统顶层 ====================

class ZoneData(TypedDict):
    zone_id: str
    zone_name: str
    load: Load
    hydro: Dict[str, List[HydroUnit]]               # 内部包含 units 列表
    coal: Dict[str, List[CoalUnit]]
    gas: Dict[str, List[GasUnit]]
    biomass: Dict[str, List[BiomassUnit]]
    nuclear: Dict[str, List[NuclearUnit]]
    wind: Dict[str, List[RenewableFarm]]            # 内部键为 farms
    pv: Dict[str, List[RenewableFarm]]
    csp: Dict[str, List[CspUnit]]
    re_integrated: Dict[str, List[ReIntegratedStation]] # 内部键为 stations
    hydrogen: Dict[str, List[HydrogenUnit]]
    caes: Dict[str, List[CaesUnit]]
    battery: Dict[str, List[BatteryUnit]]
    pumped_hydro: Dict[str, List[PumpedHydroUnit]]
    demand_response: Dict[str, List[DemandResponseCompany]] # 内部键为 companies
    reserve_requirement: ReserveRequirement

class SystemData(TypedDict):
    system: SystemMeta
    zones: List[ZoneData]
    inter_zonal: Dict[str, Any]                     # 包含 lines 和 inter_provincial_schedule
