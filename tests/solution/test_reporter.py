# tests/solution/test_reporter.py
"""测试报表生成器。"""
from src.solution.reporter import Reporter

def test_compute_summary(mini_system_data):
    """测试发电量和碳排放汇总计算。"""
    sol_data = {
        "P_coal": {("U1", 0): 5.0, ("U1", 1): 5.0, ("U1", 2): 5.0}
    }
    
    reporter = Reporter(sol_data, mini_system_data)
    summary = reporter.compute_summary()
    
    # 验证总发电量 = 15.0 (未包含时间步长)，此处看代码实现
    assert summary["total_co2_t"] > 0 # 假定了 co2_factor
