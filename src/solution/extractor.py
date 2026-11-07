#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 19:31
@Author  : weiyutao
@File    : extractor.py

结果提取模块：从解算完毕的 Model 提取全部变量取值并表格化存储。

对应 MATLAB doc/matlab/synergy_hainan_30_quick.m 六、结果输出（L2032–2116）的角色：
MATLAB 逐个 value() 手抄变量清单（功率/弃电/状态/备用/能量四类），
Python 侧 Model 自带 _vars 登记表，直接遍历登记表即可，
各模块（含乙模块）新增变量自动覆盖，无需维护清单。

大类：
- 变量取值：extract_var / extract_all —— 标量返回 float，索引组返回 {键元组: float}
- 表格化：to_dataframe —— 行=设备（键去末维）、列=小时（末维 t），
  与 MATLAB 明细页、strategy.u_solution 的 (设备, T) 矩阵同构

细节参考：doc/matlab/plot_hainan_results.m export_hainan_details（L978）
"""

from typing import Dict, Union

import pandas as pd

from ..core.model import Model


# ─────────────────────────────────────────────────────────────────────────────
# 变量取值
# ─────────────────────────────────────────────────────────────────────────────

class SolutionExtractor:
    """结果提取器：持解算完的模型容器，提供变量取值与表格化。"""

    def __init__(self, model: Model) -> None:
        """初始化提取器。

        Args:
            model (Model): 已 solve 完成的模型容器。

        Returns:
            None
        """
        self.model = model

    def extract_var(self, var_name: str) -> Union[float, Dict[tuple, float]]:
        """提取单个变量组的求解结果。

        Args:
            var_name (str): 变量组名称（与 add_var 时的 name 一致）。

        Returns:
            Union[float, Dict[tuple, float]]: 标量组返回 float；索引组返回 {索引元组: 取值}。
        """
        var_group = self.model.get_var(var_name)
        if isinstance(var_group, dict):
            return {key: self.model.get_value(v) for key, v in var_group.items()}
        return self.model.get_value(var_group)

    def extract_all(self) -> Dict[str, Union[float, Dict[tuple, float]]]:
        """提取登记表内全部变量组的求解结果。

        Returns:
            Dict[str, Union[float, Dict[tuple, float]]]: {变量组名: 取值}。
        """
        return {name: self.extract_var(name) for name in self.model._vars}


    # ─────────────────────────────────────────────────────────────────────────────
    # 表格化
    # ─────────────────────────────────────────────────────────────────────────────

    def to_dataframe(self, var_name: str) -> pd.DataFrame:
        """把索引变量组转为宽表：行=设备（键去末维）、列=小时（末维 t）。

        键维度不是 2 的组返回长表（idx_0/idx_1/... + value 列）。
        键有缺失说明变量组建得不完整，让 pivot 直接报错，不补 0。

        Args:
            var_name (str): 变量组名称。

        Returns:
            pd.DataFrame: 宽表（设备×小时）或长表。
        """
        var_dict = self.extract_var(var_name)
        if not isinstance(var_dict, dict):
            raise TypeError(f"{var_name} 是标量变量，无索引可表格化")
        records = [(*key, val) for key, val in var_dict.items()]
        width = len(next(iter(var_dict)))
        df = pd.DataFrame(records, columns=[f"idx_{i}" for i in range(width)] + ["value"])
        if width == 2:
            df = df.pivot(index="idx_0", columns="idx_1", values="value")
        return df
