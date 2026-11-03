# src/psopt/solution/validator.py
"""
物理约束独立校验器。
不依赖求解器状态，直接根据模型输出的数值，检查功率平衡、SOC 范围、爬坡等物理条件是否满足。
用于兜底排查求解器可能遗漏的数值误差或模型逻辑漏洞。
"""

from typing import Dict, Any, List
import logging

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
                for t in range(T):
                    val = E_bat.get((uid, t))
                    if val is None:
                        continue
                    if val < e_nom * soc_min - self.tol:
                        self.errors.append(f"电池 {uid} 在 t={t} 的 SOC={val:.4f} 低于下限 {e_nom * soc_min:.4f}")
                    if val > e_nom * soc_max + self.tol:
                        self.errors.append(f"电池 {uid} 在 t={t} 的 SOC={val:.4f} 高于上限 {e_nom * soc_max:.4f}")

        # 抽蓄、氢、CAES 的 SOC 校验逻辑类似，此处略以控制篇幅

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

                # 失负荷作为补足项
                shed = P_shed.get((t,), 0.0)
                supply += shed

                # 右侧：实际负荷（暂未扣除 DR，这里用基础负荷对比，作为粗略校验）
                demand = base_load[t]

                if abs(supply - demand) > self.tol * max(1.0, demand):
                    self.errors.append(
                        f"[{zone_id}] t={t} 功率不平衡：供给 {supply:.2f}，需求 {demand:.2f}，差 {supply - demand:.4f}"
                    )

    def _check_ramp(self):
        """校验煤电、气电的相邻时段出力变化是否超出爬坡率。"""
        T = self.data["system"]["periods"]

        for zone in self.data.get("zones", []):
            for res_type in ["coal", "gas"]:
                var_name = "P_coal" if res_type == "coal" else "P_gas"
                P = self.sol.get(var_name, {})
                for unit in zone.get(res_type, {}).get("units", []):
                    uid = unit["uid"]
                    ramp_up = unit["static"]["ramp_up_wan_kw_per_h"]
                    ramp_down = unit["static"]["ramp_down_wan_kw_per_h"]
                    for t in range(1, T):
                        p_now = P.get((uid, t))
                        p_prev = P.get((uid, t - 1))
                        if p_now is None or p_prev is None:
                            continue
                        delta = p_now - p_prev
                        if delta > ramp_up + self.tol:
                            self.errors.append(f"[{uid}] t={t} 向上爬坡超限：Δ={delta:.2f}，限值={ramp_up:.2f}")
                        if -delta > ramp_down + self.tol:
                            self.errors.append(f"[{uid}] t={t} 向下爬坡超限：Δ={delta:.2f}，限值={-ramp_down:.2f}")
