# tests/conftest.py
"""
Pytest 全局夹具。
提供最小可用的 Mock 数据和模型，便于各测试文件复用。
"""

import pytest
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter


@pytest.fixture
def empty_model():
    """返回一个干净的 Gurobi 模型容器。"""
    return Model(solver=GurobiAdapter())


@pytest.fixture
def mini_system_data():
    """返回 1 个 zone、1 台机组、3 个时段的极简数据，用于单元测试。"""
    T = 3
    return {
        "system": {
            "name": "TestSys",
            "year": 2030,
            "timestep_h": 1,
            "periods": T,
            "static": {
                "co2_emission_cap_t": 1e9,
                "re_utilization_target": 0.0
            },
            "timeseries": {
                "is_heating_t": [0] * T
            }
        },
        "zones": [
            {
                "zone_id": "Z1",
                "zone_name": "测试区",
                "load": {
                    "static": {
                        "peak_load_wan_kw": 10.0,
                        "annual_energy_yi_kwh": None,
                        "security_min_wan_kw": 0.0,
                        "shed_penalty_wan_yuan_per_wan_kwh": 100.0,
                        "max_shed_ratio": 0.1
                    },
                    "timeseries": {"p_load_wan_kw_t": [5.0, 5.0, 5.0]}
                },
                "coal": {
                    "units": [{
                        "uid": "U1",
                        "p_nom_wan_kw": 10.0,
                        "static": {
                            "ramp_up_wan_kw_per_h": 5.0,
                            "ramp_down_wan_kw_per_h": 5.0,
                            "startup_cost_wan_yuan": 1.0,
                            "shutdown_cost_wan_yuan": 1.0,
                            "min_up_h": 1,
                            "min_down_h": 1,
                            "fuel_a": 0.0,
                            "fuel_b": 10.0,
                            "fuel_c": 0.0,
                            "co2_factor_t_per_wan_kwh": 0.8,
                            "co2_price_yuan_per_t": 80.0,
                            "fom_wan_yuan_per_wan_kw_year": 0.0,
                            "so2_factor_kg_per_wan_kwh": 0.0,
                            "nox_factor_kg_per_wan_kwh": 0.0,
                            "dust_factor_kg_per_wan_kwh": 0.0,
                            "so2_price_yuan_per_kg": 0.0,
                            "nox_price_yuan_per_kg": 0.0,
                            "dust_price_yuan_per_kg": 0.0,
                            "p_min_ratio_heating": 0.3,
                            "p_min_ratio_nonheating": 0.3,
                            "p_max_derate_ratio_heating": 0.0,
                            "p_max_derate_ratio_nonheating": 0.0
                        },
                        "timeseries": {"maintenance_t": [0, 0, 0]}
                    }]
                },
                "gas": {"units": []},
                "nuclear": {"units": []},
                "biomass": {"units": []},
                "hydro": {"units": []},
                "wind": {"farms": []},
                "pv": {"farms": []},
                "csp": {"units": []},
                "re_integrated": {"stations": []},
                "hydrogen": {"units": []},
                "caes": {"units": []},
                "battery": {"units": []},
                "pumped_hydro": {"units": []},
                "demand_response": {"companies": []},
                "reserve_requirement": {
                    "static": {"hot_ratio": 0.0, "cold_ratio": 0.0, "basis": "weekly_max_load"},
                    "timeseries": {"weekly_max_load_wan_kw": []}
                }
            }
        ],
        "inter_zonal": {"lines": [], "inter_provincial_schedule": {"schedules": []}}
    }
