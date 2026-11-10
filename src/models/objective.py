# src/psopt/models/objective.py
"""
目标函数组装模块。
各个设备模型（如煤电、气电、储能）在构建约束时，会同步构建自身的成本表达式 (Expr)，
本模块负责将这些分散的表达式汇总为全局的目标函数。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_objective(model: Model, cost_expressions: list[Expr]):
    """
    将所有设备的运行成本汇总并设置为模型的目标函数。
    
    
    发电侧的成本这里做一个各类电源成本的累加
    储能侧也是

    
    Args:
        model: 模型实例
        cost_expressions: 各设备模块返回的成本表达式列表
    """
    total_cost = 0.0
    for expr in cost_expressions:
        if expr is not None:
            total_cost = total_cost + expr
            
    # 将最终的总成本表达式设置为最小化目标
    model.set_objective(total_cost, sense="minimize")
