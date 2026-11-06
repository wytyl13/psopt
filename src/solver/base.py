# src/psopt/solver/base.py
"""
本模块定义了所有底层求解器适配器必须遵循的抽象基类 (BaseSolver)。
上层代数建模模块（core）仅依赖此基类提供的接口，不依赖任何具体的求解器 API。
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

class BaseSolver(ABC):
    """
    求解器适配器抽象基类。
    负责将上层的代数对象翻译为具体求解器的原生对象（变量、表达式、约束），并执行求解。
    """

    @abstractmethod
    def get_num_vars(self) -> int:
        """
        [抽象方法] 返回当前模型变量总数
        """
        pass
    
    
    @abstractmethod
    def write_lp(self, path: str) -> None:
        """
        [抽象方法] 将模型导出为 LP 文件。
        """
        pass

    @abstractmethod
    def get_num_constrs(self) -> int:
        """
        [抽象方法] 返回当前模型约束总数。
        """
        pass


    @abstractmethod
    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """
        [抽象方法] 添加变量。
        
        Args:
            name: 变量名称
            lb: 变量下界
            ub: 变量上界
            vtype: 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)
            
        Returns:
            底层求解器的原生变量对象
        """
        pass

    @abstractmethod
    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """
        [抽象方法] 添加约束。
        
        Args:
            lhs: 约束左侧的底层表达式对象
            sense: 约束符号 ('<=', '>=', '==')
            rhs: 约束右侧的底层表达式对象
            name: 约束名称
            
        Returns:
            底层求解器的原生约束对象
        """
        pass

    @abstractmethod
    def set_objective(self, expr: Any, sense: str) -> None:
        """
        [抽象方法] 设置目标函数。
        
        Args:
            expr: 底层表达式对象
            sense: 优化方向 ('minimize' 或 'maximize')
        """
        pass

    @abstractmethod
    def relax_integers(self) -> None:
        """
        [抽象方法] 将模型中所有二进制/整数变量松弛为连续变量。
        主要用于 5 阶段求解策略中的阶段 1（LP 体检）和阶段 3（固定启停后的 LP 求解）。
        """
        pass

    @abstractmethod
    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """
        [抽象方法] 执行求解。
        
        Args:
            options: 求解器参数选项（如时间限制、MIPGap 等）
            
        Returns:
            求解状态字符串（如 'OPTIMAL', 'INFEASIBLE', 'TIME_LIMIT'）
        """
        pass

    @abstractmethod
    def get_value(self, var: Any) -> float:
        """
        [抽象方法] 获取底层变量在求解后的数值。
        """
        pass

    @abstractmethod
    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """
        [抽象方法] 修改变量上下界（用于固定/解除固定变量）。

        Args:
            var: 底层求解器的原生变量对象
            lb: 新下界
            ub: 新上界
        """
        pass

    @abstractmethod
    def set_vtype(self, var: Any, vtype: str) -> None:
        """
        [抽象方法] 修改变量类型（用于五阶段策略中的松弛与恢复）。

        Args:
            var: 底层求解器的原生变量对象
            vtype: 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)
        """
        pass
