# src/psopt/core/env.py
"""
本模块定义建模环境上下文 (Env)。
用于隔离不同模型的命名空间，并管理全局配置。
"""

class Env:
    """建模环境上下文。"""
    
    def __init__(self, name: str = "psopt_model"):
        self.name = name
        # 可以在这里预留全局配置，例如：是否开启严格检查
        self.strict_mode = True
