# src/psopt/simulation/rolling_window.py
"""
滚动窗口切片模块。
负责将 8760h 的全年时段，按照 336h 窗口大小、168h 步长进行切分。
"""
from typing import List, Tuple

class RollingWindow:
    """滚动窗口生成器。"""

    def __init__(self, total_periods: int = 8760, window_size: int = 336, step_size: int = 168):
        """
        Args:
            total_periods: 总时段数（通常为 8760）
            window_size: 窗口大小（默认 336h，即两周）
            step_size: 步长（默认 168h，即一周）
        """
        self.total_periods = total_periods
        self.window_size = window_size
        self.step_size = step_size

    def get_windows(self) -> List[Tuple[int, int]]:
        """
        生成窗口的 [start, end) 索引列表。
        处理尾部逻辑：保证最后一个窗口尽可能包含 window_size 个时段。
        """
        windows = []
        start = 0
        
        while start < self.total_periods:
            # 默认窗口结束位置
            end = start + self.window_size
            
            # 如果当前窗口超出了总时间，并且总时间足够大，则向前平移窗口
            if end > self.total_periods:
                end = self.total_periods
                start = max(0, end - self.window_size)
                windows.append((start, end))
                break
            
            windows.append((start, end))
            if end == self.total_periods:
                break
            start += self.step_size
            
        return windows
