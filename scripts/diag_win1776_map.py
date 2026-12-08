# 诊断脚本 B：把 gurobi IIS（win1776_iis.ilp）里的通名 R/C 映射回语义名
# 原理：LP 文件行序 = 子模型 A[keep] 行序、列序 = free 列序，两者都可从
# 重建模型（不求解）确定性复算；行名取自活 COPT 模型的约束名。
# 用法：python scripts/diag_win1776_map.py
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.run_full import build_full_model
from src.simulation.trunc_strategy import build_column_hours

OUT = os.path.join("output", "diag_win1776")

model, raw = build_full_model(8760, log_file=None, console_log=False, solver="copt")
mt = model.get_matrix()
names = mt["var_names"]
A = mt["A"].tocsr()
vt = mt["vtype"]
hours = build_column_hours(model, names)
T = int(hours.max()) + 1
is_int = np.isin(vt, ["B", "I"])

# 复算 window_submodel 的 free/keep（lo/hi 与 diag_win1776.py 相同）
FIRST, LAST, BACK, LOOK = 1776, 1847, 24, 72
lo = max(0, FIRST - BACK)
hi = min(T - 1, LAST + LOOK)
free = (hours < 0) | ((hours >= lo) & (hours <= hi))
A_free = A[:, free].tocsr()
keep = np.flatnonzero(np.diff(A_free.indptr) > 0)
free_idx = np.flatnonzero(free)
print(f"[map] 子模型行 {len(keep)}，自由列 {free_idx.size}", flush=True)

# 活 COPT 模型取行名（顺序 = add_constr 顺序 = 矩阵行序），连同映射件缓存免重建
row_names = [r.name for r in model.solver.model.getConstrs()]
assert len(row_names) == A.shape[0], f"行名数 {len(row_names)} != 行数 {A.shape[0]}"
np.savez(os.path.join(OUT, "map_cache.npz"), names=names, hours=hours, vt=vt,
         keep=keep, free_idx=free_idx, row_names=np.array(row_names, dtype=object))

# 解析 ilp：Subjects To 段里带 "<e=" 标记的是 IIS 强制行；Bounds 段同理
# gurobi .ilp 格式：强制约束以 "<e=" / ">e=" / "=e=" 结尾，强制变量界类似
ilp = open(os.path.join(OUT, "win1776_iis.ilp"), encoding="utf-8").read()
sec = None
iis_rows, iis_cols = set(), set()
for line in ilp.splitlines():
    s = line.strip()
    if s in ("Subject To", "Subjects To", "Bounds", "End"):
        sec = s
        continue
    if not s:
        continue
    if sec in ("Subject To", "Subjects To"):
        mrow = re.match(r"^(R\d+)\s*:", s)
        if mrow:
            iis_rows.add(int(mrow.group(1)[1:]))  # COPT LP 通名 0 起编
            for mcol in re.finditer(r"\bC(\d+)\b", s):
                iis_cols.add(int(mcol.group(1)))
    elif sec == "Bounds":
        mcol = re.match(r"^(?:-\s*infinity\s*<=\s*)?(C\d+)\s", s)
        if mcol:
            iis_cols.add(int(mcol.group(1)[1:]))

print(f"[map] IIS 强制行 {len(iis_rows)} 条，强制界列 {len(iis_cols)} 个", flush=True)

from collections import Counter
fam = Counter()
with open(os.path.join(OUT, "iis_rows_named.txt"), "w", encoding="utf-8") as f:
    for i in sorted(iis_rows):
        if i < len(keep):
            nm = row_names[keep[i]]
            fam[re.sub(r"[-_]?\d+$", "", nm)] += 1
            f.write(nm + "\n")
        else:
            f.write(f"<越界 R{i+1}>\n")
print("[map] IIS 行族分布：")
for k, v in fam.most_common(20):
    print(f"    {v:4d}  {k}")

with open(os.path.join(OUT, "iis_cols_named.txt"), "w", encoding="utf-8") as f:
    for j in sorted(iis_cols):
        f.write(names[free_idx[j]] + "\n")
print(f"[map] 明细 → iis_rows_named.txt / iis_cols_named.txt", flush=True)
