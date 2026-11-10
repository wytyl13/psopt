# src/psopt/models/__init__.py
"""
物理模型构建层。
包含所有发、输、配、储、荷等设备的约束构建函数，以及目标函数的组装逻辑。
"""

from .objective import build_objective

# 检修前置模型
from .maint_plan import solve_maintenance_plan

# 常规电源
from .coal import build_coal
from .gas import build_gas
from .biomass import build_biomass
from .nuclear import build_nuclear
from .hydro import build_hydro

# 新能源
from .renewable import build_renewable
from .csp import build_csp
from .re_integrated import build_re_integrated

# 储能
from .storage import build_storage

# 负荷与网络
from .load import build_load_and_dr
from .network import build_network
from .system import build_system_constraints

__all__ = [
    "build_objective",
    "solve_maintenance_plan",
    "build_coal",
    "build_gas",
    "build_biomass",
    "build_nuclear",
    "build_hydro",
    "build_renewable",
    "build_csp",
    "build_re_integrated",
    "build_storage",
    "build_load_and_dr",
    "build_network",
    "build_system_constraints"
]
