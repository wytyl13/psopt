# src/psopt/models/hydro.py
"""
常规水电运行模型构建模块。

Word 对应关系：
- 2.1.4「径流式水电运行模型」：运行约束、固定运行维护成本；
- 2.1.5「库容式水电运行模型」：出力上下限约束、周期可发电量约束、
  固定运行维护成本、弃水量及弃水惩罚。

单位约定：功率为万千瓦，电量为万千瓦时，成本为万元。
"""
from ..core.model import Model
from ..core.expr import Expr, sum_exprs
import datetime

def build_hydro(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建径流式和库容式水电的变量、约束及成本表达式。"""
    hydro_units = zone_data.get("hydro", {}).get("units", [])
    if not hydro_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    year = sys_data["system"]["year"]
    uids = [u["uid"] for u in hydro_units]

    # ==================== 1. 决策变量 ====================
    # Word 2.1.4、2.1.5：水电实际有功出力 P_i,t^hydro。
    # P_hydro[uid, t] 表示机组 uid 在时段 t 的实际发电功率。
    P = model.add_var("P_hydro", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    # Word 2.1.5「（1）出力上下限约束」中的向上旋转备用 R_i,t^hydro。
    # Word 公式：R_i,t^hydro >= 0；代码通过变量下界 lb=0 实现。
    # 径流式水电及不具备备用能力的库容式水电在后续约束中固定 R=0。
    R = model.add_var("R_hydro", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    total_cost = 0.0
    cost_items = []  # O(N²) 链式累加改列表收集，循环后 sum_exprs 二分合并（2026-11-22）

    def get_periods(period_type: str) -> list:
        """生成 Word 2.1.5 中调节周期 s 对应的时段集合 T_s。"""
        periods = {}
        current_time = datetime.datetime(year, 1, 1)
        for t in range(T):
            if period_type == "day":
                key = current_time.date()
            elif period_type == "week":
                # 与 MATLAB 一致，用本周周日的日期标记调节周期。
                days_since_sunday = (current_time.weekday() + 1) % 7
                key = current_time.date() - datetime.timedelta(days=days_since_sunday)
            elif period_type == "month":
                key = current_time.year, current_time.month
            elif period_type == "season":
                # 冬季为 12–2 月，12 月归入下一年的冬季。其余季节从 3、6、9 月开始。
                month = current_time.month
                season_year = current_time.year + (month == 12)
                key = season_year, (month % 12) // 3
            else:
                raise ValueError(f"未知的水电调节周期: {period_type}")
            periods.setdefault(key, []).append(t)
            current_time += datetime.timedelta(hours=dt)
        return list(periods.values())

    # ==================== 2. 机组约束与成本 ====================
    for unit in hydro_units:
        uid = unit["uid"]
        unit_type = unit["type"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]

        # Word 符号对应：forced_t -> P_i,t^hydro,for，expected_t -> P_i,t^hydro,exp。
        forced_t = ts["forced_output_wan_kw_t"]
        expected_t = ts["expected_output_wan_kw_t"]

        # Word 2.1.4/2.1.5「三、运行成本」：固定运行维护成本。
        # Word 公式：C_hydro^fix = Σ_i c_i^hydro,fix * P_i^hydro,rated。
        # 年度费用按本周期小时数折算（MATLAB fixedCostScale 口径，2026-11-11 同步方案 #6）。
        fom = st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760
        cost_items.append(fom)

        if unit_type == "ror":
            # ---------------- Word 2.1.4 径流式水电运行模型 ----------------
            for t in range(T):
                # Word 2.1.4「二、运行约束」：径流式水电实际有功出力约束。
                # Word 公式：P_i,t^hydro,for <= P_i,t^hydro <= P_i,t^hydro,exp。
                # 代码将双边约束拆分为下限和上限两条约束；当强迫出力等于
                # 预想出力时，实际出力被固定在该值。
                model.add_constr(P[uid, t] >= forced_t[t], name=f"hydro_ror_pmin_{uid}_{t}")
                model.add_constr(P[uid, t] <= expected_t[t], name=f"hydro_ror_pmax_{uid}_{t}")

                # 工程实现约束：Word 2.1.4 未设置径流式水电备用变量，
                # 因此将共用变量 R_hydro 固定为 0。
                model.add_constr(R[uid, t] == 0, name=f"hydro_ror_r_{uid}_{t}")
        
        elif unit_type == "res":
            # ---------------- Word 2.1.5 库容式水电运行模型 ----------------
            periods = get_periods(st["regulation_period"])

            # Word 2.1.5「（2）周期可发电量约束」中的平均可发功率。
            # avg_t 对应逐时展开后的 P_i,t^hydro,avg。
            avg_t = ts["avg_output_wan_kw_t"]
            curtail_penalty = st.get("curtail_water_penalty_wan_yuan_per_wan_kwh", 0.0)
            can_hot = 1.0 if st["can_provide_hot_reserve"] else 0.0

            # Word 2.1.5「四、弃水量及弃水惩罚」：弃水对应电量
            # E_i,s^hydro,curt，且 E_i,s^hydro,curt >= 0。
            # E_hydro_curt[uid, s] 表示机组 uid 在调节周期 s 的弃水电量，
            # 非负约束由变量下界 lb=0 实现。
            E_curt = model.add_var(
                f"E_hydro_curt_{uid}", 
                index_set=[(uid, s) for s in range(len(periods))],
                lb=0.0, ub=float('inf'), vtype='C'
            )

            for t in range(T):
                # Word 2.1.5「（1）出力上下限约束」。
                # Word 公式①：P_i,t^hydro,for <= P_i,t^hydro。
                # Word 公式②原为 P_i,t^hydro <= P_i,t^hydro,exp - R_i,t^hydro；
                # 对方主脚本 L1193 改为 P_i,t^hydro <= P_i,t^hydro,exp（PLAN P2.4）。
                model.add_constr(P[uid, t] >= forced_t[t], name=f"hydro_res_pmin_{uid}_{t}")
                model.add_constr(P[uid, t] <= expected_t[t], name=f"hydro_res_pmax_{uid}_{t}")

                # 热备用 = 预想出力 − 实际出力：R_i,t^hydro = CanHotReserve_i × (P_i,t^hydro,exp − P_i,t^hydro)。
                # 原 Word/MATLAB 为 0 ≤ R ≤ CAP_i × CanHotReserve_i（对方主脚本 L1197，PLAN P2.4）。
                model.add_constr(R[uid, t] == can_hot * (expected_t[t] - P[uid, t]), name=f"hydro_res_hot_{uid}_{t}")

            # Word 2.1.5「（2）周期可发电量约束」及
            # 「四、弃水量及弃水惩罚」。
            for s, times_in_period in enumerate(periods):
                # Word 周期电量原含预留备用 Σ(P + R)·Δt；对方主脚本 L1199 只算实际出力，
                # 备用不占周期电量（PLAN P2.4）。
                period_gen = sum_exprs(P[uid, t] * dt for t in times_in_period)

                # Word 可发电量定义：E_i,s^hydro = P_i,s^hydro,avg * H_s * Δt。
                # 输入数据已展开为逐时平均出力，故使用等价离散形式：
                # 代码等价形式：E_i,s^hydro = Σ_{t∈T_s} P_i,t^hydro,avg * Δt。
                available_energy = sum(avg_t[t] * dt for t in times_in_period)

                # Word「周期可发电量约束」原为 Σ(P + R)·Δt <= E_i,s^hydro，现同上只算 P。
                # Word「弃水对应电量定义」：E_i,s^hydro,curt = E_i,s^hydro - Σ_{t∈T_s} P_i,t^hydro * Δt。
                # Word「弃水电量非负约束」：E_i,s^hydro,curt >= 0。
                # 代码将以上公式合并为等价的水能平衡等式；弃水非负性
                # 由 E_curt 的变量下界保证。
                model.add_constr(
                    period_gen + E_curt[uid, s] == available_energy,
                    name=f"hydro_res_balance_{uid}_{s}"
                )

                # Word 2.1.5「四、弃水量及弃水惩罚」：弃水惩罚成本。
                # Word 公式：C_hydro^curt = Σ_i Σ_s c_i^hydro,curt * E_i,s^hydro,curt。
                cost_items.append(E_curt[uid, s] * curtail_penalty)

    # 返回水电固定运维成本与弃水惩罚成本之和，供系统总目标函数汇总。
    total_cost = sum_exprs(cost_items)
    return total_cost
