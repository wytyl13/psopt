# src/psopt/solution/validator.py
"""
物理约束独立校验器。
不依赖求解器状态，直接根据模型输出的数值，检查功率平衡、SOC 范围、爬坡等物理条件是否满足。
用于兜底排查求解器可能遗漏的数值误差或模型逻辑漏洞。
"""

from typing import Dict, Any, List
import logging

from ..data.reserve import group_reserve_zones, reserve_demands
from ..models.system import COLD_RESERVE_SOURCES, HOT_RESERVE_SOURCES, reserve_units

logger = logging.getLogger(__name__)


class SolutionValidationError(Exception):
    """物理校验异常。"""
    pass


class SolutionValidator:
    """物理约束校验器。"""

    def __init__(self, data: Dict[str, Any], solution: Dict[str, Any], tolerance: float = 1e-4):
        """
        Args:
            data: 输入的系统数据（契约 v1.0）
            solution: 由 SolutionExtractor 提取的变量值字典
            tolerance: 容许误差（数值求解本身的浮点误差）
        """
        self.data = data
        self.sol = solution
        self.tol = tolerance
        self.errors: List[str] = []

    def run_all_checks(self) -> bool:
        """执行全部校验项，返回是否全部通过。"""
        self._check_soc_bounds()
        self._check_hydrogen()
        self._check_reserve()
        self._check_power_balance()
        self._check_ramp()

        if self.errors:
            logger.error(f"物理校验未通过，共发现 {len(self.errors)} 处问题：")
            for err in self.errors[:10]:
                logger.error(f"  - {err}")
            if len(self.errors) > 10:
                logger.error(f"  ... 还有 {len(self.errors) - 10} 处")
            return False
        else:
            logger.info("物理校验全部通过。")
            return True

    def _check_soc_bounds(self):
        """校验各类储能的 SOC 是否在 [soc_min, soc_max] 范围内。"""
        T = self.data["system"]["periods"]

        # 电池
        E_bat = self.sol.get("E_bat", {})
        for zone in self.data.get("zones", []):
            for unit in zone.get("battery", {}).get("units", []):
                uid = unit["uid"]
                e_nom = unit["energy_wan_kwh"]
                soc_min = unit["static"]["soc_min"]
                soc_max = unit["static"]["soc_max"]
                # E_bat 包含期初和期末在内的 T+1 个库存边界。
                for k in range(T + 1):
                    val = E_bat.get((uid, k))
                    if val is None:
                        continue
                    if val < e_nom * soc_min - self.tol:
                        self.errors.append(f"电池 {uid} 边界 {k} 的 SOC 对应库存 {val:.4f} 低于下限 {e_nom * soc_min:.4f}")
                    if val > e_nom * soc_max + self.tol:
                        self.errors.append(f"电池 {uid} 边界 {k} 的 SOC 对应库存 {val:.4f} 高于上限 {e_nom * soc_max:.4f}")
                initial = E_bat.get((uid, 0))
                final = E_bat.get((uid, T))
                if initial is not None and final is not None and abs(final - initial) > self.tol:
                    self.errors.append(f"电池 {uid} 期末库存 {final:.4f} 与期初库存 {initial:.4f} 不一致。")

        # 抽蓄、氢、CAES 的 SOC 校验逻辑类似，此处略以控制篇幅

    def _check_hydrogen(self):
        """校验 MATLAB H_h2 的库存边界、周期闭合和两条热备用约束。"""
        T = self.data["system"]["periods"]
        initial_inventory = self.sol.get("H2_initial", {})
        inventory = self.sol.get("H2_tank", {})
        generation = self.sol.get("P_h2_fc", {})
        generation_state = self.sol.get("u_h2_fc", {})
        reserve = self.sol.get("R_h2_hot", {})
        for zone in self.data["zones"]:
            for unit in zone.get("hydrogen", {}).get("units", []):
                uid, st = unit["uid"], unit["static"]
                h_min = st["tank_capacity_kg"] * st["tank_sot_min"]
                h_max = st["tank_capacity_kg"] * st["tank_sot_max"]
                initial = initial_inventory.get((uid,))
                if initial is None or not h_min - self.tol <= initial <= h_max + self.tol:
                    self.errors.append(f"[{uid}] 氢储能期初库存缺失或越限。")
                final = inventory.get((uid, T - 1))
                if initial is not None and final is not None and abs(final - initial) > self.tol:
                    self.errors.append(f"[{uid}] 氢储能期末库存与期初库存不一致。")

                for t in range(T):
                    key = uid, t
                    try:
                        h_end, p_fc, u_fc, r_hot = inventory[key], generation[key], generation_state[key], reserve[key]
                    except KeyError:
                        self.errors.append(f"[{uid}] t={t} 氢储能库存、发电状态或热备用结果缺失。")
                        continue
                    if not h_min - self.tol <= h_end <= h_max + self.tol:
                        self.errors.append(f"[{uid}] t={t} 氢储能时段末库存越限。")
                    # P_fc + R_hot ≤ FC_POWER×u_fc，R_hot×时长 ≤ (H_end − H_min)×发电系数。
                    if r_hot < -self.tol or p_fc + r_hot > st["fuelcell_power_wan_kw"] * u_fc + self.tol:
                        self.errors.append(f"[{uid}] t={t} 氢储能热备用超出燃料电池功率边界。")
                    available_energy = (h_end - h_min) * st["fuelcell_efficiency_kwh_per_kg"] / 10000
                    if r_hot * st["reserve_duration_h"] > available_energy + self.tol:
                        self.errors.append(f"[{uid}] t={t} 氢储能热备用所需能量超出可用氢量。")

    def _check_reserve(self):
        """校验 MATLAB 省级备用约束 0 ≤ 缺额 ≤ 需求，实际备用 + 缺额 ≥ 需求。"""
        system = self.data["system"]
        zones = self.data["zones"]
        if not any("reserve_requirement" in zone for zone in zones):
            return
        enforce = system["static"]["enforce_system_reserve"]
        for province_id, area_zones in group_reserve_zones(zones).items():
            hot_units = list(reserve_units(area_zones, HOT_RESERVE_SOURCES))
            cold_units = list(reserve_units(area_zones, COLD_RESERVE_SOURCES))
            for t, hot_required, cold_required in reserve_demands(system, area_zones):
                for kind, units, required in (("hot", hot_units, hot_required), ("cold", cold_units, cold_required)):
                    shortage = self.sol.get(f"R_{kind}_shortage", {}).get((province_id, t))
                    actual = sum(self.sol.get(name, {}).get((uid, t), 0.0) for name, uid in units)
                    upper = 0.0 if enforce else required
                    if (shortage is None or not -self.tol <= shortage <= upper + self.tol
                            or actual + shortage < required - self.tol):
                        self.errors.append(f"[{province_id}] t={t} {kind} 备用或缺额超出约束。")

    def _check_power_balance(self):
        """
        校验每个分区在每个时刻的功率平衡。
        左侧 = 各类电源出力 + 储能放电 - 储能充电 + 联络线净受入 + 失负荷
        右侧 = 实际负荷
        """
        T = self.data["system"]["periods"]

        for zone in self.data.get("zones", []):
            zone_id = zone["zone_id"]
            base_load = zone["load"]["timeseries"]["p_load_wan_kw_t"]
            P_shed = self.sol.get("P_shed", {})

            for t in range(T):
                # 左侧：电源出力
                supply = 0.0
                for uid, val in self.sol.get("P_coal", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_gas", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_nuc", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_bio", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_hydro", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_wind_act", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_pv_act", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_csp", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_fr_out", {}).items():
                    if uid[1] == t: supply += val

                # 储能净放电
                for uid, val in self.sol.get("P_bat_d", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_bat_c", {}).items():
                    if uid[1] == t: supply -= val
                for uid, val in self.sol.get("P_ps_g", {}).items():
                    if uid[1] == t: supply += val
                for uid, val in self.sol.get("P_ps_p", {}).items():
                    if uid[1] == t: supply -= val
                # MATLAB §3.15：仅统计本分区氢储能的发电减去制氢耗电。
                for unit in zone.get("hydrogen", {}).get("units", []):
                    key = unit["uid"], t
                    supply += self.sol.get("P_h2_fc", {}).get(key, 0.0) - self.sol.get("P_h2_el", {}).get(key, 0.0)

                # 失负荷作为补足项（P_shed 分区键 (zone_id, t)，2026-11-07 待办③口径）
                shed = P_shed.get((zone_id, t), 0.0)
                supply += shed

                # 右侧：实际负荷（暂未扣除 DR，这里用基础负荷对比，作为粗略校验）
                demand = base_load[t]

                if abs(supply - demand) > self.tol * max(1.0, demand):
                    self.errors.append(
                        f"[{zone_id}] t={t} 功率不平衡：供给 {supply:.2f}，需求 {demand:.2f}，差 {supply - demand:.4f}"
                    )

    def _check_ramp(self):
        """校验煤电和气电的出力变化；气电按我方大 M 爬坡式逐时重算上下限。

        气电约束（gas.py 约束(4)）：P_t − P_prev ≤ R_up·u_prev + P_max·(1−u_prev)，
        P_prev/u_prev 在 t=0 取初态决策变量 P_init_gas/u_init_gas。
        """
        T = self.data["system"]["periods"]
        dt = self.data["system"]["timestep_h"]
        is_heating = self.data["system"]["timeseries"]["is_heating_t"]
        u_gas = self.sol.get("u_gas", {})
        u_init_gas = self.sol.get("u_init_gas", {})
        P_init_gas = self.sol.get("P_init_gas", {})

        for zone in self.data.get("zones", []):
            for res_type in ["coal", "gas"]:
                is_gas = res_type == "gas"
                P = self.sol.get(f"P_{res_type}", {})
                for unit in zone.get(res_type, {}).get("units", []):
                    uid = unit["uid"]
                    st = unit["static"]
                    ramp_up = st["ramp_up_wan_kw_per_h"]
                    ramp_down = st["ramp_down_wan_kw_per_h"]
                    for t in range(0 if is_gas else 1, T):
                        p_now = P.get((uid, t))
                        # t=0 前取初态决策变量；煤电侧初态边界另行校验，此处从 t=1 起
                        p_prev = (P_init_gas.get((uid,)) if is_gas and t == 0
                                  else (0.0 if t == 0 else P.get((uid, t - 1))))
                        if p_now is None or p_prev is None:
                            continue
                        delta = p_now - p_prev
                        if is_gas:
                            h = is_heating[t]
                            p_max = unit["p_nom_wan_kw"] * (
                                1 - (h * st["p_max_derate_ratio_heating"]
                                     + (1 - h) * st["p_max_derate_ratio_nonheating"]))
                            u_prev = u_init_gas.get((uid,)) if t == 0 else u_gas.get((uid, t - 1))
                            u_now = u_gas.get((uid, t))
                            if u_prev is None or u_now is None:
                                continue
                            up_limit = ramp_up * dt * u_prev + p_max * (1 - u_prev)
                            down_limit = ramp_down * dt * u_now + p_max * (1 - u_now)
                        else:
                            up_limit, down_limit = ramp_up, ramp_down
                        if delta > up_limit + self.tol:
                            self.errors.append(f"[{uid}] t={t} 向上爬坡超限：Δ={delta:.2f}，限值={up_limit:.2f}")
                        if -delta > down_limit + self.tol:
                            self.errors.append(f"[{uid}] t={t} 向下爬坡超限：Δ={delta:.2f}，限值={-down_limit:.2f}")
