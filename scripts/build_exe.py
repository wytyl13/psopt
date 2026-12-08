#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/12/02 19:55
@Author  : weiyutao
@File    : build_exe.py

打包脚本：把 API 服务 run_server.py 用 PyInstaller 打成单文件 exe，输出 dist/psopt_server.exe。
未选的求解器整包排除；服务路径用不到但静态分析会收进来的包见 EXCLUDES。

用法：
  python scripts/build_exe.py                         # 四个求解器全带
  python scripts/build_exe.py --solvers gurobi,copt   # 只带指定求解器
"""

import argparse
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# 求解器名（API.md params.solver 取值）→ pip 包名
SOLVERS = {"gurobi": "gurobipy", "copt": "coptpy", "cplex": "cplex", "highs": "highspy"}
# 静态分析收进来、服务路径用不到的包（归档 xref 查实的导入链）：
#   pandas 按需导入的绘图 / Excel / SQL / 统计；scipy.sparse 牵出的 scipy 其余子包；
#   scipy 测试工具与 anyio 可选的 pytest；pydantic 可选的类型检查
#   （opentelemetry 不能排：fastapi.telemetry 导入期无条件 import；
#   scipy.sparse.csgraph 不能排：scipy.sparse.__init__ 无条件 from . import csgraph）
EXCLUDES = ["matplotlib", "openpyxl", "scipy.stats", "sqlite3", "pytest", "_pytest",
            "tomli", "scipy.cluster", "scipy.datasets", "scipy.fft",
            "scipy.fftpack", "scipy.integrate", "scipy.interpolate", "scipy.io", "scipy.misc",
            "scipy.ndimage", "scipy.odr", "scipy.optimize", "scipy.signal",
            "scipy.special", "scipy.spatial"]


def main() -> None:
    """按所选求解器调 PyInstaller，退出码原样返回。"""
    p = argparse.ArgumentParser(description="打包 psopt API 服务为单文件 exe")
    p.add_argument("--solvers", default=",".join(SOLVERS),
                   help="打包的求解器，逗号分隔；默认全带（gurobi/copt/cplex/highs）")
    solvers = p.parse_args().solvers.split(",")
    if unknown := set(solvers) - SOLVERS.keys():
        p.error(f"未知求解器 {sorted(unknown)}，可选 {list(SOLVERS)}")
    # 1. 未选的求解器整包排除，加上服务路径用不到的包
    excludes = [pkg for name, pkg in SOLVERS.items() if name not in solvers] + EXCLUDES
    # 2. 静态分析收不全的求解器文件：gurobipy 有 pyd 内部动态加载的扩展模块；highspy 的 msvcp140 在包外目录
    extras = ["--collect-all=gurobipy"] if "gurobi" in solvers else []
    if "highs" in solvers:
        libs = Path(find_spec("highspy").origin).parent.parent / "highspy.libs"
        extras.append(f"--add-binary={libs};highspy.libs")
    # 3. 单文件打包；app 由 uvicorn 按字符串导入，静态分析看不到，须显式登记
    cmd = [sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm",
           "--name", "psopt_server", "--specpath", "build",
           "--hidden-import=api.server.psopt_server",
           "--runtime-hook", str(REPO / "scripts" / "exe_rthook.py"),
           *[f"--exclude-module={pkg}" for pkg in excludes], *extras, str(REPO / "run_server.py")]
    # 4. conda 环境的 DLL（ffi、expat 等）在 Library/bin，不经 conda activate 时不在 PATH 上
    env = dict(os.environ, PATH=str(Path(sys.executable).parent / "Library" / "bin")
               + os.pathsep + os.environ.get("PATH", ""))
    sys.exit(subprocess.call(cmd, cwd=REPO, env=env))


if __name__ == "__main__":
    main()
