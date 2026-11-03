# src/psopt/solution/extractor.py
"""
结果提取模块。
负责从求解完毕的 Model 容器中，按变量名提取所有变量的数值，
并转换为便于外部使用的嵌套字典 / DataFrame。
"""

from typing import Any, Dict, Union
import pandas as pd
from ..core.model import Model
from ..core.var import Var


class SolutionExtractor:
    """结果提取器。"""

    def __init__(self, model: Model):
        self.model = model

    def extract_var(self, var_name: str) -> Union[float, Dict[tuple, float]]:
        """
        提取单个变量组的求解结果。

        Args:
            var_name: 变量名称（与 add_var 时的 name 一致）

        Returns:
            若为标量变量，返回 float；
            若为多维变量，返回 Dict[tuple, float]。
        """
        var_group = self.model.get_var(var_name)

        if isinstance(var_group, dict):
            return {key: self.model.get_value(v) for key, v in var_group.items()}
        elif isinstance(var_group, Var):
            return self.model.get_value(var_group)
        else:
            raise TypeError(f"未知的变量类型: {type(var_group)}")

    def extract_all(self) -> Dict[str, Union[float, Dict[tuple, float]]]:
        """
        提取模型中注册的全部变量。

        Returns:
            Dict: {变量名: 变量取值}
        """
        result = {}
        for name in self.model._vars.keys():
            result[name] = self.extract_var(name)
        return result

    def to_dataframe(self, var_name: str, index_names: list = None) -> pd.DataFrame:
        """
        将多维变量转换为 Pandas DataFrame，便于报表分析。
        例如：P_coal 的 key 为 (uid, t)，转换为以 t 为行、uid 为列的表。

        Args:
            var_name: 变量名称
            index_names: 索引名称列表，如 ["uid", "t"]
        """
        var_dict = self.extract_var(var_name)
        if not isinstance(var_dict, dict):
            raise TypeError(f"{var_name} 不是多维变量，无法转换为 DataFrame。")

        if index_names is None:
            # 缺省用 idx_0, idx_1 ... 命名
            first_key = next(iter(var_dict.keys()))
            index_names = [f"idx_{i}" for i in range(len(first_key))]

        # 转换为 records 后 pivot
        records = []
        for key, val in var_dict.items():
            row = dict(zip(index_names, key))
            row["value"] = val
            records.append(row)
        df = pd.DataFrame(records)

        # 如果维度为 2，则透视成宽表
        if len(index_names) == 2:
            df = df.pivot(index=index_names[1], columns=index_names[0], values="value").fillna(0.0)

        return df
