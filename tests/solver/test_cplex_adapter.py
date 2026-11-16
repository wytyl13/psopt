# tests/solver/test_cplex_adapter.py
"""测试 CPLEX 适配器的底层方法与表达式包装层。

cplex 22.1 仅支持 Python 3.7~3.10，未安装的環境（如 3.12）整体跳过。
"""
import numpy as np
import pytest
import scipy.sparse as sp

from src.solver.cplex_adapter import CPLEX_AVAILABLE, CplexAdapter, _CpxVar

pytestmark = pytest.mark.skipif(not CPLEX_AVAILABLE,
                                reason="未安装 cplex（需 Python 3.10 环境）")


def test_adapter_add_and_solve():
    solver = CplexAdapter()
    x = solver.add_var("x", 0.0, 10.0, 'C')
    solver.add_constr(x, ">=", 4.0, "c1")
    solver.set_objective(x, "minimize")
    assert solver.solve() == "OPTIMAL"
    assert abs(solver.get_value(x) - 4.0) < 1e-6


def test_expr_layer_through_core_model():
    """经 core 层 Var/Expr 全链路：int 索引坍缩防护 + 手算最优值核对。

    min x + 10y + b
    s.t. x + 2y >= 10, x - y <= 3, b + x/2 == 4, b∈{0,1}
    最优 (x,y,b) = (6,3,1)，目标 37。
    """
    from src.core.model import Model

    m = Model(solver=CplexAdapter(mip_gap=0.0))
    x = m.add_var("x", lb=0.0, ub=10.0, vtype='C')
    y = m.add_var("y", lb=0.0, ub=10.0, vtype='C')
    b = m.add_var("b", lb=0.0, ub=1.0, vtype='B')
    m.add_constr(x + 2 * y >= 10)
    m.add_constr(x - y <= 3)
    m.add_constr(b + x / 2 == 4)
    m.set_objective(x + 10 * y + b, 'minimize')
    assert m.solve() == "OPTIMAL"
    assert m.get_value(x) == pytest.approx(6.0)
    assert m.get_value(y) == pytest.approx(3.0)
    assert m.get_value(b) == pytest.approx(1.0)
    assert m.get_objval() == pytest.approx(37.0)


def test_expr_layer_operators():
    """表达式层直接运算：双侧四则、一元负号、非线性 raise。"""
    x = _CpxVar(0)
    y = _CpxVar(1)
    e = x + y                       # 变量 + 变量
    assert e.coeffs == {0: 1.0, 1: 1.0} and e.const == 0.0
    e = 5 - x                       # 数字 − 变量（rsub）
    assert e.coeffs == {0: -1.0} and e.const == 5.0
    e = 3 * x - 2 * y / 4           # 左乘 + 除法
    assert e.coeffs == {0: 3.0, 1: -0.5}
    e = -(x + 1.5)                  # 一元负号
    assert e.coeffs == {0: -1.0} and e.const == -1.5
    with pytest.raises(ValueError):
        x * y                       # 变量×变量非线性


def test_get_matrix():
    solver = CplexAdapter()
    x = solver.add_var("x", 0.0, 10.0, 'C')
    y = solver.add_var("y", 0.0, 10.0, 'C')
    b = solver.add_var("b", 0.0, 1.0, 'B')
    solver.add_constr(x + 2 * y, ">=", 10)
    solver.add_constr(x - y, "<=", 3)
    solver.add_constr(b + x / 2, "==", 4)
    solver.set_objective(x + 10 * y + b + 5.0, "minimize")
    mat = solver.get_matrix()
    assert mat["A"].shape == (3, 3) and mat["A"].nnz == 6
    assert list(mat["sense"]) == ['>', '<', '=']
    assert np.allclose(mat["rhs"], [10.0, 3.0, 4.0])
    assert np.allclose(mat["obj"], [1.0, 10.0, 1.0])
    assert mat["obj_offset"] == pytest.approx(5.0)   # 目标常数走 set_offset
    assert list(mat["vtype"]) == ['C', 'C', 'B']
    assert mat["var_names"] == ["x", "y", "b"]


def test_infeasible_status():
    solver = CplexAdapter()
    x = solver.add_var("x", 0.0, 1.0, 'C')
    solver.add_constr(x, ">=", 2.0)
    solver.set_objective(x, "minimize")
    assert solver.solve() == "INFEASIBLE"
    assert solver.get_objval() is None
    assert not solver.has_solution()


def test_set_bounds_and_relax():
    """set_bounds 固定列 + relax_integers 后二进制列连续取分数值。"""
    solver = CplexAdapter()
    x = solver.add_var("x", 0.0, 10.0, 'C')
    b = solver.add_var("b", 0.0, 1.0, 'B')
    solver.add_constr(x + b, ">=", 4.0)
    solver.set_objective(x + b, "minimize")
    solver.set_bounds(x, 3.5, 3.5)
    solver.relax_integers()
    assert solver.solve() == "OPTIMAL"
    assert solver.get_value(b) == pytest.approx(0.5)   # 松弛后取分数
    assert set(solver.get_matrix()["vtype"]) == {'C'}


def test_solve_submatrix():
    """截断窗口子模型：矩阵灌入 + 分数 MIP start 取整。

    min x + 10y + b
    s.t. x + y >= 10, y + b <= 3, b∈{0,1}
    最优 (x,y,b) = (10,0,0)，目标 10。
    """
    solver = CplexAdapter()
    sub = {
        "A": sp.csr_matrix(np.array([[1.0, 1.0, 0.0], [0.0, 1.0, 1.0]])),
        "rhs": np.array([10.0, 3.0]),
        "sense": np.array(['>', '<']),
        "obj": np.array([1.0, 10.0, 1.0]),
        "lb": np.zeros(3),
        "ub": np.full(3, 10.0),
        "vt": np.array(['C', 'C', 'B']),
        "start": np.array([10.0, 0.5, 1.0]),   # y 分数，须取整后喂
    }
    xs, gap, status = solver.solve_submatrix(sub, 60.0, 0.0, "test")
    assert status == "OPTIMAL"
    assert xs == pytest.approx([10.0, 0.0, 0.0])
    assert gap == pytest.approx(0.0)
