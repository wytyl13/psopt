# tests/simulation/test_rolling_window.py
"""
测试滚动窗口的时间切片逻辑。
验证 336h 窗口、168h 步长，以及尾部 24h 的处理。
"""
from src.simulation.rolling_window import RollingWindow

def test_rolling_window_generation():
    total_periods = 8760
    window_size = 336
    step_size = 168
    
    roller = RollingWindow(total_periods, window_size, step_size)
    windows = roller.get_windows()
    
    # 预期：(8760 - 336) / 168 + 1 = 51.14，向上取整 52 个窗口
    assert len(windows) == 52
    
    # 检查第一个窗口
    assert windows[0] == (0, 336)
    
    # 检查最后一个窗口 (尾部逻辑处理)
    # 51 * 168 = 8568。最后一个窗口应当是 8760 - 336 = 8424 到 8760
    assert windows[-1] == (8424, 8760)
    assert windows[-1][1] == total_periods
