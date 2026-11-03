# tests/simulation/test_strategy.py
"""测试 5 阶段求解策略。"""
import pytest
from src.simulation.strategy import FiveStageStrategy
from src.models.coal import build_coal
from src.models.load import build_load_and_dr
from src.models.network import build_network

def test_five_stage_run(empty_model, mini_system_data):
    """极小数据上跑通完整的 5 阶段流程。"""
    zone = mini_system_data["zones"][0]
    
    # 建极简模型
    build_load_and_dr(empty_model, zone, mini_system_data)
    build_coal(empty_model, zone, mini_system_data)
    build_network(empty_model, zone, mini_system_data, mini_system_data)
    # Mock 一个目标：切负荷罚项必须进目标，否则阶段 2 会为压低出力直接全停机组
    p_shed = empty_model.get_var("P_shed")
    empty_model.set_objective(empty_model.get_var("P_coal")[("U1", 0)] + 100.0 * sum(p_shed.values()))
    
    strategy = FiveStageStrategy(empty_model, total_periods=3, window_size=3, step_size=1)
    
    try:
        strategy.run()
    except Exception as e:
        pytest.fail(f"5 阶段运行报错: {e}")
