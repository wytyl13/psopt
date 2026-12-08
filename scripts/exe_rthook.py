#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/12/02 20:40
@Author  : weiyutao
@File    : exe_rthook.py

PyInstaller runtime hook（exe 启动时最先执行的脚本），由 build_exe.py 以 --runtime-hook 登记。
打包后的 exe 不走 site 模块，内建 help 未注册，gurobipy 初始化要用，这里补上。
"""

import builtins
import pydoc

builtins.help = pydoc.help
