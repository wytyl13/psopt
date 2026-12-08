# tests/solver/test_copt_adapter.py
"""测试 COPT 适配器的截断窗口子模型 bin 导出。

未安装 coptpy 的环境整体跳过。
"""
import numpy as np
import pytest
import scipy.sparse as sp
from coptpy import COPT

from src.solver.copt_adapter import COPT_AVAILABLE, CoptAdapter

pytestmark = pytest.mark.skipif(not COPT_AVAILABLE, reason="未安装 coptpy")


def _sub(obj):
    """窗口子模型：min obj·x, s.t. x + y >= 10, y + b <= 3（x、y 连续，b 二进制）。"""
    return {
        "A": sp.csr_matrix(np.array([[1.0, 1.0, 0.0], [0.0, 1.0, 1.0]])),
        "rhs": np.array([10.0, 3.0]),
        "sense": np.array(['>', '<']),
        "obj": obj,
        "lb": np.zeros(3),
        "ub": np.full(3, 10.0),
        "vt": np.array(['C', 'C', 'B']),
        "start": np.array([10.0, 0.5, 1.0]),
    }


def test_solve_submatrix_bin(tmp_path):
    """传 bin_path 即写出（目录自动建、同名覆盖）、读回与子模型逐项一致，且不影响求解结果；不传不写。

    最优 (x,y,b) = (10,0,0)，目标 10。
    """
    solver = CoptAdapter()
    sub = _sub(np.array([1.0, 10.0, 1.0]))
    bin_path = str(tmp_path / "win_bin" / "win0-23.bin")

    # 1. 不传路径：求解基准
    xs0, gap0, status0 = solver.solve_submatrix(sub, 60.0, 0.0, "nobin")
    assert status0 == "OPTIMAL" and xs0 == pytest.approx([10.0, 0.0, 0.0]) and gap0 == pytest.approx(0.0)
    assert list(tmp_path.iterdir()) == []

    # 2. 传路径：求解结果不变，文件写出
    xs1, gap1, status1 = solver.solve_submatrix(sub, 60.0, 0.0, "bin", bin_path)
    assert (status1, gap1) == (status0, gap0) and xs1 == pytest.approx(xs0)

    # 3. 读回逐项一致
    m = solver.env.createModel("back")
    m.readBin(bin_path)
    m.setParam(COPT.Param.Logging, 0)
    vars, cons = list(m.getVars()), list(m.getConstrs())
    assert (sp.csr_matrix(m.getA()) != sub["A"]).nnz == 0 and m.rows == sub["rhs"].size
    assert [v.vtype for v in vars] == list(sub["vt"])
    assert [v.lb for v in vars] == list(sub["lb"]) and [v.ub for v in vars] == list(sub["ub"])
    assert [v.getInfo(COPT.Info.Obj) for v in vars] == list(sub["obj"])
    assert [(c.lb, c.ub) for c in cons] == [(10.0, COPT.INFINITY), (-COPT.INFINITY, 3.0)]

    # 4. 同名覆盖：回退档写同一路径，读回是后写的这份
    sub2 = _sub(np.array([2.0, 10.0, 1.0]))
    solver.solve_submatrix(sub2, 60.0, 0.0, "bin2", bin_path)
    m2 = solver.env.createModel("back2")
    m2.readBin(bin_path)
    m2.setParam(COPT.Param.Logging, 0)
    assert [v.getInfo(COPT.Info.Obj) for v in m2.getVars()] == list(sub2["obj"])
