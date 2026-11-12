# MATLAB-Python 同步修改方案

- 日期：2026-11-11
- 差异审计依据：《Python版与MATLAB版约束与输入对比.md》（同放项目根目录）；MATLAB 行号指 2261 行版 `doc/matlab/synergy_hainan_30_quick_gurobi_trunc.m`
- 分工口径：Python 改的注明文件与详细策略；MATLAB 改的只给思路

## 修改方案

| # | 问题 | 修改方 | 修改方案 |
|---|---|---|---|
| 1 | 需求响应缺"最大响应时长"约束（Python 只限最大功率，不限单次连续时长） | **Python** | **文件**：load.py。①新增二元 `z_cut`（键 (企业, t)，仅削减型 4 家，约 4×T 个）；②现有 `dr_cut_max` 行改为 `P_cut ≤ min(cut_max, potential, avail) · z_cut`；③新增行 `z_cut ≤ avail_t`（邀约外 z=0，滑窗与邀约窗口等价的前提，MATLAB L1412 同款）；④新增滑窗族：`t∈[0, T−L−1]` 建 `Σ_{τ=t}^{t+L} z_cut ≤ L`，`L=floor(max_duration_h/dt)`（任意连续 L+1 小时至少 1 小时不响应）。**新增输入**：`dr_enterprises[i].max_duration_h`（小时，削减型必填>0；本地从 Excel「需求响应企业」MaxDuration_h 列抄值进 JSON 备份 .bak）；contract 声明+validator load 节校验+登记后端待补。转移负荷维持占位（待办⑨） |
| 2 | 切负荷不一致（MATLAB 新增峰值惩罚 shedPeakCost、小时比例上限写法不同） | **暂不改** | 待 MATLAB 侧确认最终形式后再定，本轮 Python 不动 |
| 3 | 光热启停爬坡：Python 大 M（启停时刻不限制），MATLAB 用启停爬坡率限制 | **MATLAB** | 思路：二选一——MATLAB 改大 M 与煤/气一致（删 START/STOP_RAMP），或维持现状由 Python 后续跟进；改动只在 csp 爬坡两行 |
| 4 | 友好站储能老化费用：Python 计老化成本，MATLAB 为 0 | **MATLAB** | 思路：按 Python re_integrated 的口径补——`capex×更换系数/(2×容量×循环寿命)` 按充放电功率计入目标；统一为"计"口径 |
| 5 | 最小开停机尾端：Python 前望式 `t+U>T` 整行跳过（末端启动可只开 1 小时），MATLAB 回望式无此漏洞 | **Python** | **文件**：coal.py、gas.py（两处同构）。改法（截断式，不动主体）：`if t + U <= T` 的跳过改为——`t+U>T` 时建截断行 `Σ_{τ=t}^{T−1} u ≥ (T−t)·y_st`（按剩余时长开到周期末）；min_down 对称建 `Σ (1−u) ≥ (T−t)·y_sd` 版本；`t+U≤T` 的行与现状逐字不变。biomass.py 已是回望累计式无尾端问题，**不动**。无新增输入。约束族计数变（coal/gas 各 +≤U 行），check_one 登记同步 |
| 6 | 固定运维费未按周期折算（T<8760 时成本偏大） | **Python** | **未折算 4 处**（其余模块已折算，JSON 已有 `fixed_cost_reference_hours: 8760`）：①nuclear.py:54 `fom×p_nom` 补 `×T/8760`；②hydro.py:78 同补，顺手 `.get(…,0.0)` 改直接索引（缺键报错红线；乙模块，按分工乙执行）；③re_integrated.py:61-62 友好站风光 om 两行各补 `×T/8760`（乙模块同上）；④load.py:92 DR 企业 `fixed_om` 补 `×T/8760`。分母 8760 写死，DECISIONS 登记；reporter 相关汇总列同步核对。无新增输入。8760 运行数值不变，短周期两侧成本从此可比 |
| 7a | 省间互济惩罚口径：Python 按通道绝对流量 F_abs 计费（一进一出各罚），MATLAB 按省级净送出正部计费（可抵消） | **Python** | **文件**：network.py 3.3 节。①新增连续变量 `P_inter_export`（键 (province_id, t)，lb=0），省级分组复用 src/data/reserve.py；②两条线性化 `P_inter_export ≥ 0`、`P_inter_export ≥ −该省净受入`（净受入=该省通道 F_inter 之和）；③`inter_cost` 改 `Σ c·dt·P_inter_export`；④删 `F_inter_abs` 变量及绝对值约束族（无成本挂靠即死变量）；⑤reporter 只取 F_inter，不受影响。**输入**：删通道级 `penalty_wan_yuan_per_wan_kwh`；新增 `system.static.inter_export_penalty_wan_yuan_per_wan_kwh`（=MATLAB interExportPenaltyCost 元÷1e4），**不补占位值**（channels 空表整段跳过键不被读，真实值在对方新版 Excel，待通道数据来时一并补）；contract/validator system 节同步增删 |
| 7b | 煤电分段冗余：MATLAB 带 4 个二元 z（凸成本下冗余，占其二元 40%） | **MATLAB** | 思路：确认节点曲线凸后删 z（Python δ 式无 z 已验证等价）；可减约 40% 二元变量 |
| 8 | 排放输入方式：MATLAB 碳排节点表（速率 vs 出力），Python 按吨标煤排放因子×煤耗 | **MATLAB** | 思路：改为 Python 的因子式（排放=折线煤耗×co2_factor_t_per_t_coal），或保留节点表但在文档登记差异口径 |
| — | 周期前状态（MATLAB 第 0=第 1 时刻 vs Python 初态决策变量） | **都不改** | 维持各现口径（Python 侧 DECISIONS 2026-11-10 已定），不列入本轮同步 |

## 执行顺序

#6（最小、纯成本）→ #5（两文件截断行）→ #1（最大，新变量族+新键）→ #7a（结构改动但空表不激活）。每步过 check_one + pytest 基线后汇报。

**进度（2026-11-11）**：Python 侧全部完成——#6 六处（含乙侧 hydro/re_integrated 两处，经授权代改；时长/折算口径见 DECISIONS 同日条）、#5、#1、#7a 落地，check_one 五模块全绿、pytest 71/1 基线持平、run_full 24h SUCCESS。#1 时长键用 JSON 既有 `max_response_duration_h`（原拟新增 `max_duration_h` 作废）；#2 待 MATLAB 侧确认形式；#3/#4/#7b/#8 为 MATLAB 方任务。
