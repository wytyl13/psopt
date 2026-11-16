# tests/solver/test_highs_adapter.py
"""测试 HiGHS 适配器：基础方法、core 层全链路、截断窗口接口。"""
import numpy as np
import pytest
import scipy.sparse as sp

from src.solver.highs_adapter import HIGHS_AVAILABLE, HighsAdapter

pytestmark = pytest.mark.skipif(not HIGHS_AVAILABLE, reason="未安装 highspy")


def test_adapter_add_and_solve():
    solver = HighsAdapter()
    x = solver.add_var("x", 0.0, 10.0, 'C')
    y = solver.add_var("y", 0.0, 10.0, 'C')
    solver.add_constr(x, ">=", 4.0, "c1")
    solver.add_constr(x, ">=", 0.5 * y, "c2")   # 右侧为表达式（无常数项，constant=None 路径）
    solver.set_objective(x, "minimize")
    assert solver.solve() == "OPTIMAL"
    assert abs(solver.get_value(x) - 4.0) < 1e-6


def test_expr_layer_through_core_model():
    """经 core 层 Var/Expr 全链路（highspy 原生运算符重载直接透传）+ 手算最优值核对。

    min x + 10y + b
    s.t. x + 2y >= 10, x - y <= 3, b + x/2 == 4, b∈{0,1}
    最优 (x,y,b) = (6,3,1)，目标 37。
    """
    from src.core.model import Model

    m = Model(solver=HighsAdapter(mip_gap=0.0))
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


def test_solution_readable_after_modification():
    """改界后解仍可读（策略层「读解→固定→重解」契约；HiGHS value_valid 翻
    False 由 solve 时刻整解缓存兜住）。"""
    solver = HighsAdapter()
    x = solver.add_var("x", 0.0, 10.0, 'C')
    solver.add_constr(x, ">=", 4.0)
    solver.set_objective(x, "minimize")
    solver.solve()
    solver.set_bounds(x, 3.5, 3.5)
    assert solver.has_solution()
    assert solver.get_value(x) == pytest.approx(4.0)   # 读 solve 时刻缓存


def test_get_matrix():
    solver = HighsAdapter()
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
    assert mat["obj_offset"] == pytest.approx(5.0)
    assert list(mat["vtype"]) == ['C', 'C', 'B']       # B 由整数+[0,1] 界反推
    assert mat["var_names"] == ["x", "y", "b"]
    # 全连续时 HiGHS integrality_ 清空，vtype 须回退全 'C'
    solver.relax_integers()
    assert set(solver.get_matrix()["vtype"]) == {'C'}


def test_infeasible_status():
    solver = HighsAdapter()
    x = solver.add_var("x", 0.0, 1.0, 'C')
    solver.add_constr(x, ">=", 2.0)
    solver.set_objective(x, "minimize")
    assert solver.solve() == "INFEASIBLE"
    assert solver.get_objval() is None
    assert not solver.has_solution()


def test_set_bounds_and_relax():
    """set_bounds 固定列 + relax_integers 后二进制列连续取分数值。"""
    solver = HighsAdapter()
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
    """截断窗口子模型：passModel 矩阵灌入 + 分数 MIP start 取整。

    min x + 10y + b
    s.t. x + y >= 10, y + b <= 3, b∈{0,1}
    最优 (x,y,b) = (10,0,0)，目标 10。
    """
    solver = HighsAdapter()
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
