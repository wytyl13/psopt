# tests/models/test_gas.py
"""测试气电模型构建。"""
from src.models.gas import build_gas

def test_build_gas(empty_model, mini_system_data):
    """测试气电约束与成本生成。"""
    # 给 Mock 数据塞入一台气电
    zone = mini_system_data["zones"][0]
    zone["gas"]["units"] = [{
        "uid": "G1",
        "p_nom_wan_kw": 5.0,
        "static": {
            "ramp_up_wan_kw_per_h": 5.0, "ramp_down_wan_kw_per_h": 5.0,
            "startup_cost_wan_yuan": 0.1, "shutdown_cost_wan_yuan": 0.1,
            "min_up_h": 1, "min_down_h": 1,
            "fuel_cost_wan_yuan_per_wan_kwh": 0.5,
            "co2_factor_t_per_wan_kwh": 0.4, "co2_price_yuan_per_t": 80.0,
            "fom_wan_yuan_per_wan_kw_year": 0.0,
            "p_min_ratio_heating": 0.1, "p_min_ratio_nonheating": 0.1,
            "p_max_derate_ratio_heating": 0.0, "p_max_derate_ratio_nonheating": 0.0
        },
        "timeseries": {"maintenance_t": [0, 0, 0]}
    }]
    
    cost = build_gas(empty_model, zone, mini_system_data)
    assert cost is not None
    P_gas = empty_model.get_var("P_gas")
    assert len(P_gas) == 3 # 3个时段
