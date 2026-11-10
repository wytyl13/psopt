# -*- coding: utf-8 -*-
"""
燃煤火力发电机组年度检修安排优化模型(COPT 求解器版)
模型依据《火电检修.pdf》:8年周期、A-C-C-C 四年固定循环、年度容量加权检修工作量均衡(绝对偏差最小)。
输入:机组输入表.xlsx    输出:检修优化结果_COPT.xlsx
注:Gurobi 版与 COPT 版除「求解器 API 调用」(标有 [SOLVER] 的行)外,其余代码完全一致。
"""
import os
import math
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
import coptpy as cp
from coptpy import COPT   # [SOLVER]

BASE = os.path.dirname(os.path.abspath(__file__))
INPUT_FILE = os.path.join(BASE, '机组输入表.xlsx')
OUTPUT_FILE = os.path.join(BASE, '检修优化结果_COPT.xlsx')
FIG_FILE = os.path.join(BASE, '检修优化结果_COPT.png')

# ======================= 1. 读取输入 =======================
gp_df = pd.read_excel(INPUT_FILE, sheet_name='全局参数').set_index('参数')['取值']
START_YEAR = int(gp_df['起始年份'])
TARGET = int(gp_df['目标年度序号'])
NY = int(gp_df['规划年数'])
TIME_LIMIT = float(gp_df['求解时间限制(s)'])
MIP_GAP = float(gp_df['MIP Gap'])
assert NY == 8, '规划年数固定为8(两个A-C-C-C循环)'
assert 1 <= TARGET <= NY, '目标年度序号需在1~8之间'

unit_df = pd.read_excel(INPUT_FILE, sheet_name='机组输入')
unit_df = unit_df[unit_df['是否参与检修(1/0)'] == 1].reset_index(drop=True)
assert len(unit_df) > 0, '没有参与检修的机组'
dur_tab = pd.read_excel(INPUT_FILE, sheet_name='检修工期表').values.tolist()
dur_tab.sort(key=lambda r: r[0])

# ======================= 2. 数据预处理 =======================
def interp_days(p, lo_key, hi_key):
    """容量(万千瓦)→检修工期(天):分段线性插值,区间外取边界值,结果向上取整。
    dur_tab 每行: [P下限, P上限, A下限, A上限, C下限, C上限]"""
    if p < dur_tab[0][0]:                       # 小于最低区间:取最低区间工期下限
        t = dur_tab[0][lo_key]
    elif p >= dur_tab[-1][1]:                   # 大于等于最高区间上限:取最高区间工期上限
        t = dur_tab[-1][hi_key]
    else:
        for r in dur_tab:
            if r[0] <= p < r[1]:
                t = r[lo_key] + (r[hi_key] - r[lo_key]) / (r[1] - r[0]) * (p - r[0])
                break
        else:                                   # 区间之间存在空档时取下一区间下限
            t = next(r[lo_key] for r in dur_tab if r[0] > p)
    return int(math.ceil(round(t, 9)))          # round 防止浮点误差导致多进一天

FIX_COL = '指定循环方案(1~4,空=优化)'
names = unit_df['机组名称'].tolist()
N = range(len(names))
Y = range(1, NY + 1)
P = {i: unit_df.loc[i, '额定容量(MW)'] / 10.0 for i in N}              # MW → 万千瓦
DA = {i: interp_days(P[i], 2, 3) for i in N}                            # A级工期(天)
DC = {i: interp_days(P[i], 4, 5) for i in N}                            # C级工期(天)
FIX = {i: (None if pd.isna(unit_df.loc[i, FIX_COL]) else int(unit_df.loc[i, FIX_COL])) for i in N}

# 8年平均年度检修工作量(常数): Qbar = Σ P_i(2·DA_i + 6·DC_i) / 8
QBAR = sum(P[i] * (2 * DA[i] + 6 * DC[i]) for i in N) / NY

# ======================= 3. 建立模型 =======================
env = cp.Envr()                      # [SOLVER]
model = env.createModel("overhaul")   # [SOLVER]

# 决策变量: x[i,y]=1 第y年A级检修, 0 为C级检修;  dev[y] 年度工作量与均值的绝对偏差上界
x = {(i, y): model.addVar(lb=0, ub=1, vtype=COPT.BINARY, name=f'x_{i}_{y}') for i in N for y in Y}
dev = {y: model.addVar(lb=0, vtype=COPT.CONTINUOUS, name=f'dev_{y}') for y in Y}

# 年度总检修工作量 Q_y = Σ_i P_i [ DA_i x + DC_i (1-x) ]
Q = {y: cp.quicksum(P[i] * (DA[i] * x[i, y] + DC[i] * (1 - x[i, y])) for i in N) for y in Y}

# 目标: min Σ dev_y
model.setObjective(cp.quicksum(dev[y] for y in Y), COPT.MINIMIZE)

# 绝对值线性化: Q_y - Qbar <= dev_y ;  Qbar - Q_y <= dev_y
for y in Y:
    model.addConstr(Q[y] - QBAR <= dev[y], name=f'dev_up_{y}')
    model.addConstr(QBAR - Q[y] <= dev[y], name=f'dev_lo_{y}')

# A-C-C-C 固定周期: 任意连续四年恰有一次A级检修 (y=1..5),并隐含 x[i,y+4]=x[i,y] 及8年内共2次A级
for i in N:
    for y in range(1, NY - 2):
        model.addConstr(cp.quicksum(x[i, t] for t in range(y, y + 4)) == 1, name=f'cycle_{i}_{y}')

# 用户指定循环方案: 方案k => 第k年为A级
for i in N:
    if FIX[i] is not None:
        assert FIX[i] in (1, 2, 3, 4), f'{names[i]} 指定循环方案须为1~4'
        model.addConstr(x[i, FIX[i]] == 1, name=f'fix_{i}')

# ======================= 4. 求解 =======================
model.setParam(COPT.Param.TimeLimit, TIME_LIMIT)   # [SOLVER]
model.setParam(COPT.Param.Threads, 1)              # [SOLVER] 固定单线程, 保证可复现
model.setParam(COPT.Param.RelGap, MIP_GAP)         # [SOLVER]
VAL = lambda v: v.x                                # [SOLVER]

def run():
    model.solve()                                  # [SOLVER]
    ok = model.hasmipsol                           # [SOLVER]
    return ok, model.status, (model.objval if ok else None)   # [SOLVER]

# 第一阶段: 最小化总绝对偏差
HAS_SOL, STATUS, OBJ = run()
if not HAS_SOL:
    raise RuntimeError(f'未得到可行解, 求解状态: {STATUS}')
print(f'\n[阶段1] 求解状态: {STATUS}    目标函数(总绝对偏差): {OBJ:.2f} 万千瓦·天')

# 第二阶段(确定性打破平局): 该问题存在大量等价最优解(同容量机组可互换、整体可平移),
# 不同求解器/线程/种子会选到不同的解。这里把阶段1目标锁定为不劣于最优值,
# 再以固定权重 Σ (i+1)·y·x[i,y] 作为次级目标,使最优解唯一,从而不同次运行、不同求解器结果一致。
model.addConstr(cp.quicksum(dev[y] for y in Y) <= OBJ * (1 + MIP_GAP) + 1e-4, name='lock_obj')
model.setObjective(cp.quicksum((i + 1) * y * x[i, y] for i in N for y in Y), COPT.MINIMIZE)
HAS_SOL, STATUS, _ = run()
if not HAS_SOL:
    raise RuntimeError(f'阶段2未得到可行解, 求解状态: {STATUS}')
OBJ = sum(abs(sum(P[i] * (DA[i] if VAL(x[i, y]) > 0.5 else DC[i]) for i in N) - QBAR) for y in Y)
print(f'[阶段2] 求解状态: {STATUS}    总绝对偏差(回算): {OBJ:.2f} 万千瓦·天')

# ======================= 5. 结果整理与输出 =======================
lvl = {(i, y): ('A' if VAL(x[i, y]) > 0.5 else 'C') for i in N for y in Y}
days = {(i, y): (DA[i] if lvl[i, y] == 'A' else DC[i]) for i in N for y in Y}
Qy = {y: sum(P[i] * days[i, y] for i in N) for y in Y}

col = {y: f'第{y}年({START_YEAR + y - 1})' for y in Y}
plan = pd.DataFrame({'机组': names, '额定容量(万千瓦)': [P[i] for i in N]})
for y in Y:
    plan[col[y]] = [lvl[i, y] for i in N]
plan['循环方案'] = [next(y for y in range(1, 5) if lvl[i, y] == 'A') for i in N]

plan_days = pd.DataFrame({'机组': names})
for y in Y:
    plan_days[col[y]] = [days[i, y] for i in N]

workload = pd.DataFrame({
    '年度': [col[y] for y in Y],
    '年度检修工作量(万千瓦·天)': [Qy[y] for y in Y],
    '8年平均(万千瓦·天)': [QBAR] * NY,
    '绝对偏差(万千瓦·天)': [abs(Qy[y] - QBAR) for y in Y],
    'A级机组数': [sum(lvl[i, y] == 'A' for i in N) for y in Y],
    'A级机组容量(万千瓦)': [sum(P[i] for i in N if lvl[i, y] == 'A') for y in Y]})

params = pd.DataFrame({'机组': names, '原始容量(MW)': unit_df['额定容量(MW)'],
                       '转换容量(万千瓦)': [P[i] for i in N],
                       'A级检修工期(天)': [DA[i] for i in N], 'C级检修工期(天)': [DC[i] for i in N]})

target = pd.DataFrame({'机组': names, '额定容量(万千瓦)': [P[i] for i in N],
                       '检修等级': [lvl[i, TARGET] for i in N],
                       '检修工期(天)': [days[i, TARGET] for i in N]})

with pd.ExcelWriter(OUTPUT_FILE, engine='openpyxl') as w:
    target.to_excel(w, sheet_name=f'目标年度(第{TARGET}年)', index=False)
    plan.to_excel(w, sheet_name='8年检修等级', index=False)
    plan_days.to_excel(w, sheet_name='8年检修工期', index=False)
    workload.to_excel(w, sheet_name='年度工作量', index=False)
    params.to_excel(w, sheet_name='机组工期参数', index=False)
    for ws in w.book.worksheets:
        for c in ws.columns:
            ws.column_dimensions[c[0].column_letter].width = max(12, max(len(str(v.value or '')) for v in c) * 1.6 + 2)

# ======================= 6. 可视化 =======================
plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'PingFang SC', 'Noto Sans CJK SC']
plt.rcParams['axes.unicode_minus'] = False
C_A, C_C, C_BAR, C_AVG = '#D1495B', '#A8C5DA', '#2E6F9E', '#333333'

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, max(5, 0.55 * len(names) + 2.5)),
                               gridspec_kw={'width_ratios': [1.5, 1]})

# (a) 检修等级热力图: 行=机组, 列=年度, 单元格内标注检修工期
grid = [[1 if lvl[i, y] == 'A' else 0 for y in Y] for i in N]
ax1.imshow(grid, cmap=ListedColormap([C_C, C_A]), aspect='auto', vmin=0, vmax=1)
for i in N:
    for y in Y:
        ax1.text(y - 1, i, f"{lvl[i, y]}\n{days[i, y]}天", ha='center', va='center', fontsize=8,
                 color='white' if lvl[i, y] == 'A' else '#1c3b52')
ax1.set_xticks(range(NY)); ax1.set_xticklabels([f'第{y}年\n{START_YEAR + y - 1}' for y in Y], fontsize=9)
ax1.set_yticks(list(N)); ax1.set_yticklabels([f'{names[i]} ({P[i]:.1f}万kW)' for i in N], fontsize=9)
ax1.set_xticks([k - 0.5 for k in range(NY + 1)], minor=True)
ax1.set_yticks([k - 0.5 for k in range(len(names) + 1)], minor=True)
ax1.grid(which='minor', color='white', linewidth=1.5); ax1.tick_params(which='minor', length=0)
ax1.set_title('各机组8年检修等级及工期', fontsize=12)
ax1.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=C_A), plt.Rectangle((0, 0), 1, 1, color=C_C)],
           labels=['A级检修', 'C级检修'], loc='upper center', bbox_to_anchor=(0.5, -0.1), ncol=2, frameon=False)

# (b) 年度检修工作量与8年平均值
bars = ax2.bar(list(Y), [Qy[y] for y in Y], color=C_BAR, width=0.6)
ax2.axhline(QBAR, color=C_AVG, linestyle='--', linewidth=1.2, label=f'8年平均 {QBAR:.1f}')
for y, b in zip(Y, bars):
    ax2.text(b.get_x() + b.get_width() / 2, b.get_height(), f'{Qy[y]:.1f}', ha='center', va='bottom', fontsize=8)
lo, hi = min(Qy.values()), max(Qy.values())
pad = max(hi - lo, 1.0) * 1.5
ax2.set_ylim(min(lo, QBAR) - pad, max(hi, QBAR) + pad)       # 截断纵轴以突出年际差异
ax2.set_xticks(list(Y)); ax2.set_xticklabels([f'第{y}年' for y in Y])
ax2.set_ylabel('年度检修工作量 (万千瓦·天)')
ax2.set_title(f'年度检修工作量均衡情况(总绝对偏差 {OBJ:.2f};纵轴已截断)', fontsize=12)
ax2.legend(frameon=False); ax2.spines[['top', 'right']].set_visible(False)

fig.suptitle('燃煤机组年度检修优化结果(COPT)', fontsize=14)
fig.tight_layout()
fig.savefig(FIG_FILE, dpi=150)
plt.close(fig)

print(plan.to_string(index=False))
print()
print(workload.to_string(index=False))
print(f'\n结果已保存: {OUTPUT_FILE}\n图形已保存: {FIG_FILE}')
