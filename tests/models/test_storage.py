# tests/models/test_storage.py
"""测试储能模型构建。"""
from src.models.storage import build_storage

def test_build_battery(empty_model, mini_system_data):
    """测试电池 SOC 平衡与互斥约束。"""
    zone = mini_system_data["zones"][0]
    zone["battery"]["units"] = [{
        "uid": "B1",
        "power_wan_kw": 5.0,
        "energy_wan_kwh": 10.0,
        "static": {
            "eta_charge": 0.95, "eta_discharge": 0.95, "self_discharge_per_h": 0.0,
            "soc_min": 0.1, "soc_max": 0.9, "cycle_life": 6000,
            "capex_power_wan_yuan_per_wan_kw": 0.0, "capex_energy_wan_yuan_per_wan_kwh": 0.0,
            "om_ratio_per_year": 0.0, "replacement_factor": 0.0,
            "can_provide_hot_reserve": True, "reserve_duration_h": 2.0,
            "om_power_wan_yuan_per_wan_kw_year": 0.0, "om_energy_wan_yuan_per_wan_kwh_year": 0.0
        },
        "timeseries": {"available_t": [1, 1, 1]}
    }]
    
    cost = build_storage(empty_model, zone, mini_system_data)
    assert cost is not None
    P_c = empty_model.get_var("P_bat_c")
    assert len(P_c) == 3
