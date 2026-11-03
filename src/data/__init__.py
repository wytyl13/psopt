# src/psopt/data/__init__.py
"""
数据层模块。
负责数据契约定义、加载与严格校验。
"""

from .loader import DataLoader
from .validator import DataValidator, DataValidationError
from .contract import (
    SystemData,
    ZoneData,
    Load,
    HydroUnit,
    CoalUnit,
    GasUnit,
    NuclearUnit,
    BiomassUnit,
    RenewableFarm,
    CspUnit,
    ReIntegratedStation,
    HydrogenUnit,
    CaesUnit,
    BatteryUnit,
    PumpedHydroUnit,
    DemandResponseCompany,
    ReserveRequirement
)

__all__ = [
    "DataLoader",
    "DataValidator",
    "DataValidationError",
    "SystemData",
    "ZoneData",
    "Load",
    "HydroUnit",
    "CoalUnit",
    "GasUnit",
    "NuclearUnit",
    "BiomassUnit",
    "RenewableFarm",
    "CspUnit",
    "ReIntegratedStation",
    "HydrogenUnit",
    "CaesUnit",
    "BatteryUnit",
    "PumpedHydroUnit",
    "DemandResponseCompany",
    "ReserveRequirement"
]
