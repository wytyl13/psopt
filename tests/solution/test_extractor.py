# tests/solution/test_extractor.py
"""测试结果提取。"""
from src.solution.extractor import SolutionExtractor

def test_extract_var(empty_model):
    x = empty_model.add_var("x", lb=0, ub=10)
    empty_model.set_objective(x)
    empty_model.solve()
    
    extractor = SolutionExtractor(empty_model)
    val = extractor.extract_var("x")
    assert abs(val - 0.0) < 1e-6
