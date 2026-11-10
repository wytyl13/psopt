# tests/simulation/test_strategy.py
"""测试 5 阶段求解策略。"""
import pytest
from src.simulation.strategy import FiveStageStrategy
from src.models import (
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated, build_storage,
    build_load_and_dr, build_network, build_objective,
)
from tests.conftest import N

def test_five_stage_run(empty_model, mini_system_data):
    """真实数据（截 24h）上建全模块 + 真实目标，跑通完整的 5 阶段流程。"""
    zone = mini_system_data["zones"][0]

    # 建全模块（功率平衡取数名单 13 组变量）+ 真实目标（切负荷罚项在 load 成本内）
    costs = []
    for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
               build_renewable, build_csp, build_re_integrated, build_storage,
               build_load_and_dr):
        costs.append(fn(empty_model, zone, mini_system_data))
    build_network(empty_model, zone, mini_system_data, mini_system_data)
    build_objective(empty_model, costs)

    strategy = FiveStageStrategy(empty_model, total_periods=N, window_size=N, step_size=N // 2)

    try:
        strategy.run()
    except Exception as e:
        pytest.fail(f"5 阶段运行报错: {e}")
