# 风光模型 Word—Python—JSON 对照

> 对照对象：Word《全部模型汇总-1103.docx》2.3.1“风电出力模型”、2.3.2“光伏出力模型”及系统新能源利用率约束 / Python `src/models/renewable.py`、`src/models/network.py`、`src/models/system.py`、`src/models/objective.py`、`src/solution/reporter.py`、`src/solution/validator.py` / JSON `examples/psopt_data_1030_已填充_标注版(1).json` 中的 `wind.farms`、`pv.farms`。
>
> 核对日期：2026-11-07 仅对独立风电、光伏场站进行 Word—Python—JSON 对照。

## 结论

- `renewable.py` 已实现 Word 2.3.1、2.3.2 的核心出力分解约束：最大可用功率由实际并网功率和弃风/弃光功率两部分构成。
- `P_wind_act`、`P_wind_curt`、`P_pv_act`、`P_pv_curt` 均为连续非负变量，与 Word 的变量定义一致。
- JSON 的 `available_t` 是最大可用功率的有名值，单位为万千瓦，不是标幺值；Python 直接将其用于出力分解约束，不再乘以装机容量 `p_nom_wan_kw`。
- Word 按省份 $p$、分区 $r$、时段 $t$ 建模，Python 在单个分区内进一步按场站 `uid`、时段 `t` 建模。对同一分区内场站变量和约束求和后，可恢复 Word 的分区级模型，因此属于建模粒度细化而非公式不一致。
- 固定运行维护成本按“单位装机容量年固定运维成本 × 装机容量”计算；弃风、弃光惩罚成本按“弃电功率 × 时间步长 × 单位弃电量惩罚成本”计算，与 Word 一致。
- 风电、光伏实际并网功率已在 `network.py` 中进入系统功率平衡，弃风、弃光功率不进入功率平衡。
- `system.py` 已建立风光联合利用率下限。当前 JSON 只有一个分区，程序约束与省级口径等价；如果将来一个省包含多个分区，当前逐分区分别满足目标的写法会比省级汇总约束更严格。
- `reporter.py` 的风光电量字段名使用 `_gwh`，但当前按万千瓦时除以 10,000，实际得到的是亿千瓦时，不是 GWh，字段名与数值单位不一致。
- `SolutionValidator` 已把风光实际出力计入功率平衡复核，但尚未独立复核每个场站的“实际出力 + 弃电功率 = 最大可用功率”。

## 1. 符号、单位和程序对象

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{p,r,t}^{wind}$ | 分区风电实际并网功率 | `P_wind_act[uid, t]` 的分区内场站合计 | 万千瓦 |
| $P_{p,r,t}^{wind,curt}$ | 分区弃风功率 | `P_wind_curt[uid, t]` 的分区内场站合计 | 万千瓦 |
| $P_{p,r,t}^{wind,avail}$ | 分区风电最大可用功率 | 风电场站 `available_t[t]` 的分区合计 | 万千瓦 |
| $P_{p,r}^{wind,N}$ | 分区风电总装机容量 | 风电场站 `p_nom_wan_kw` 的分区合计 | 万千瓦 |
| $P_{p,r,t}^{pv}$ | 分区光伏实际并网功率 | `P_pv_act[uid, t]` 的分区内场站合计 | 万千瓦 |
| $P_{p,r,t}^{pv,curt}$ | 分区弃光功率 | `P_pv_curt[uid, t]` 的分区内场站合计 | 万千瓦 |
| $P_{p,r,t}^{pv,avail}$ | 分区光伏最大可用功率 | 光伏场站 `available_t[t]` 的分区合计 | 万千瓦 |
| $P_{p,r}^{pv,N}$ | 分区光伏总装机容量 | 光伏场站 `p_nom_wan_kw` 的分区合计 | 万千瓦 |
| $c_i^{wind/pv,om}$ | 场站单位装机容量年固定运维成本 | `om_wan_yuan_per_wan_kw_year` | 万元/（万千瓦·年） |
| $c_i^{wind/pv,curt}$ | 场站单位弃电量惩罚成本 | `curtail_penalty_wan_yuan_per_wan_kwh` | 万元/万千瓦时 |
| $\Delta t$ | 单个调度时段长度 | `system.timestep_h` | 小时 |

Python 使用场站索引 $i$ 对 Word 的分区变量进行细化。设 $\Omega_{p,r}^{wind}$、$\Omega_{p,r}^{pv}$ 分别为省份 $p$、分区 $r$ 内的风电和光伏场站集合，则二者的对应关系为：

$$P_{p,r,t}^{wind}=\sum_{i\in\Omega_{p,r}^{wind}}P_{i,t}^{wind}$$

$$P_{p,r,t}^{wind,curt}=\sum_{i\in\Omega_{p,r}^{wind}}P_{i,t}^{wind,curt}$$

$$P_{p,r,t}^{wind,avail}=\sum_{i\in\Omega_{p,r}^{wind}}P_{i,t}^{wind,avail}$$

光伏变量采用完全相同的聚合关系。当前代码中的 `uid` 即场站索引 $i$。

## 2. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 1 | 场站标识 | Word 以省份、分区和资源类型为主要索引 | `uid` | 作为变量及约束的场站索引 | △ Python 增加场站级细分 |
| 2 | 风电装机容量 | $P_{p,r}^{wind,N}$ | `wind.farms[].p_nom_wan_kw` | 计算风电固定运维成本，并用于输入数据上限校验 | 对应 |
| 3 | 光伏装机容量 | $P_{p,r}^{pv,N}$ | `pv.farms[].p_nom_wan_kw` | 计算光伏固定运维成本，并用于输入数据上限校验 | 对应 |
| 4 | 风电最大可用功率 | $P_{p,r,t}^{wind,avail}$ | `wind.farms[].timeseries.available_t[t]` | 直接作为 `wind_balance_<uid>_<t>` 右端常数 | 对应；有名值，不乘装机容量 |
| 5 | 光伏最大可用功率 | $P_{p,r,t}^{pv,avail}$ | `pv.farms[].timeseries.available_t[t]` | 直接作为 `pv_balance_<uid>_<t>` 右端常数 | 对应；有名值，不乘装机容量 |
| 6 | 风电固定运维单价 | $c_i^{wind,om}$ | `wind.farms[].static.om_wan_yuan_per_wan_kw_year` | 与场站装机容量相乘 | 对应 |
| 7 | 光伏固定运维单价 | $c_i^{pv,om}$ | `pv.farms[].static.om_wan_yuan_per_wan_kw_year` | 与场站装机容量相乘 | 对应 |
| 8 | 弃风惩罚单价 | $c_i^{wind,curt}$ | `wind.farms[].static.curtail_penalty_wan_yuan_per_wan_kwh` | 与逐时弃风功率及 $\Delta t$ 相乘 | 对应 |
| 9 | 弃光惩罚单价 | $c_i^{pv,curt}$ | `pv.farms[].static.curtail_penalty_wan_yuan_per_wan_kwh` | 与逐时弃光功率及 $\Delta t$ 相乘 | 对应 |
| 10 | 调度时段数 | 调度集合 $t\in T$ | `system.periods` | 决定曲线长度、变量和约束规模 | 对应 |
| 11 | 时段长度 | $\Delta t$ | `system.timestep_h` | 将弃电功率折算为弃电量 | 对应 |
| 12 | 新能源利用率目标 | 系统新能源利用率下限 $\eta^{RE}$ | `system.static.re_utilization_target` | 在 `system.py` 中建立风光联合利用率约束 | 对应；当前按分区逐个建立 |

### 2.1 `available_t` 数据口径

`available_t[t]` 表示场站在时段 $t$ 受风能或太阳能资源条件影响后可提供的最大有功功率，是已经换算到功率侧的有名值：

$$P_{i,t}^{wind/pv,avail}=available\_t_i[t]$$

程序不执行下式：

$$P_{i,t}^{wind/pv,avail}=available\_t_i[t]\times P_i^{wind/pv,N}$$

后一种写法只有在 `available_t` 是 0～1 的标幺出力系数时才成立，与当前 JSON 口径不符。`DataValidator._check_renewable()` 还会校验：

- `available_t` 长度等于 `system.periods`；
- 每个数值非负；
- `max(available_t)` 不超过场站 `p_nom_wan_kw`；
- 固定运维成本和弃电惩罚成本字段必须提供。

因此，在输入数据通过校验的前提下，有：

$$0\le P_{i,t}^{wind/pv}\le P_{i,t}^{wind/pv,avail}\le P_i^{wind/pv,N}$$

### 2.2 当前 JSON 风光数据快照

| 分区 | 类型 | 场站 | 装机容量（万千瓦） | 固定运维 | 弃电惩罚 | 曲线长度 | 最大可用功率范围（万千瓦） | 年最大可用电量（万千瓦时） |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- | ---: |
| 海南 | 风电 | 陆风 | 19 | 25 | 0.15 | 8760 | 0–12.6876 | 31,854.4628 |
| 海南 | 风电 | 海风2024度夏 | 438 | 25 | 0.15 | 8760 | 0–435.0785 | 1,484,870.5508 |
| 海南 | 光伏 | 光伏2023 | 1,166 | 18 | 0.10 | 8760 | 0–789.3820 | 1,512,888.4980 |

> 当前算例为 2030 年、8760 小时、1 小时时间步长。固定运维单位为万元/（万千瓦·年），弃电惩罚单位为万元/万千瓦时。表中年最大可用电量按 $\sum_t available\_t[t]\Delta t$ 计算。

当前 JSON 的风电最大可用电量合计为 1,516,725.0136 万千瓦时，光伏合计为 1,512,888.4980 万千瓦时，风光合计为 3,029,613.5116 万千瓦时。

## 3. 决策变量对照

| 变量 | Word | Python | 备注 |
| --- | --- | --- | --- |
| 风电实际并网功率 | $P_{p,r,t}^{wind}$ | `P_wind_act`，索引 `(uid, t)`，连续且非负 | 对同一分区场站求和后对应 Word 分区变量 |
| 弃风功率 | $P_{p,r,t}^{wind,curt}$ | `P_wind_curt`，索引 `(uid, t)`，连续且非负 | 表示可用风功率中未并网的部分 |
| 光伏实际并网功率 | $P_{p,r,t}^{pv}$ | `P_pv_act`，索引 `(uid, t)`，连续且非负 | 对同一分区场站求和后对应 Word 分区变量 |
| 弃光功率 | $P_{p,r,t}^{pv,curt}$ | `P_pv_curt`，索引 `(uid, t)`，连续且非负 | 表示可用光伏功率中未并网的部分 |
| 最大可用功率 | $P_{p,r,t}^{wind/pv,avail}$ | 不建决策变量，直接读取 `available_t[t]` | 输入参数形成的约束右端常数 |

风电和光伏实际出力、弃电功率的变量上界均设置为无穷大，但由于出力分解等式右端为非负常数，且两个变量均非负，二者实际上都不会超过 `available_t[t]`，因此不需要重复增加显式上界约束。

## 4. 约束对照

> 判定标记：`√` 表示 Python 与 Word 约束一致或数学等价；`×` 表示当前实现与 Word 不等价，需要整改；`△` 和 `⚠` 用于标记实现粒度或适用范围差异。

### 4.1 △ Word 分区级与 Python 场站级索引关系

Word 2.3.1、2.3.2 以省份 $p$、分区 $r$、时段 $t$ 为索引；Python 对每个场站 $i$ 建立出力分解约束。以风电为例，Python 对每个 $i\in\Omega_{p,r}^{wind}$ 建立：

$$P_{i,t}^{wind}+P_{i,t}^{wind,curt}=P_{i,t}^{wind,avail}$$

将分区内全部场站约束相加，可得：

$$\sum_iP_{i,t}^{wind}+\sum_iP_{i,t}^{wind,curt}=\sum_iP_{i,t}^{wind,avail}$$

即 Word 的分区级约束：

$$P_{p,r,t}^{wind}+P_{p,r,t}^{wind,curt}=P_{p,r,t}^{wind,avail}$$

光伏同理。因此，场站级实现比 Word 保留了更多空间信息，同时能严格聚合为 Word 公式。

### 4.2 风电出力约束 √

Word 2.3.1“风电出力模型—约束条件—出力约束”：

$$P_{p,r,t}^{wind}+P_{p,r,t}^{wind,curt}=P_{p,r,t}^{wind,avail}$$

Python 对每个风电场站和时段建立约束族 `wind_balance_<uid>_<t>`：

```python
P_wind_act[uid, t] + P_wind_curt[uid, t] == available_t[t]
```

`available_t[t]` 是万千瓦有名值，直接对应公式右端，不与 `p_nom_wan_kw` 相乘。

### 4.3 风电变量非负约束 √

Word 2.3.1“风电出力模型—约束条件—出力约束”还要求：

$$P_{p,r,t}^{wind}\ge0$$

$$P_{p,r,t}^{wind,curt}\ge0$$

Python 在创建 `P_wind_act` 和 `P_wind_curt` 时统一设置 `lb=0.0`，通过变量下界实现上述约束，不再生成单独命名的线性约束。

### 4.4 光伏出力约束 √

Word 2.3.2“光伏出力模型—约束条件—出力约束”：

$$P_{p,r,t}^{pv}+P_{p,r,t}^{pv,curt}=P_{p,r,t}^{pv,avail}$$

Python 对每个光伏场站和时段建立约束族 `pv_balance_<uid>_<t>`：

```python
P_pv_act[uid, t] + P_pv_curt[uid, t] == available_t[t]
```

### 4.5 光伏变量非负约束 √

Word 2.3.2“光伏出力模型—约束条件—出力约束”还要求：

$$P_{p,r,t}^{pv}\ge0$$

$$P_{p,r,t}^{pv,curt}\ge0$$

Python 在创建 `P_pv_act` 和 `P_pv_curt` 时统一设置 `lb=0.0`，与 Word 一致。

### 4.6 设备容量限制 √（约束与数据校验共同实现）

Word 的设备能力描述要求实际出力不超过场站装机容量。Python 没有重复增加 $P_{i,t}^{wind/pv}\le P_i^{wind/pv,N}$，而是通过以下两层关系实现：

$$P_{i,t}^{wind/pv}\le P_{i,t}^{wind/pv,avail}$$

$$P_{i,t}^{wind/pv,avail}\le P_i^{wind/pv,N}$$

第一层由“实际出力 + 非负弃电功率 = 最大可用功率”隐含保证，第二层由 `DataValidator._check_renewable()` 在建模前校验。因此，在合法输入下，实际出力不会超过装机容量。

## 5. 系统衔接

### 5.1 系统功率平衡衔接 √

`network.py` 将每个场站的实际并网功率加入时段 $t$ 的电源出力：

$$P_t^{gen}\supset\sum_iP_{i,t}^{wind}+\sum_jP_{j,t}^{pv}$$

程序对应对象为 `P_wind_act[uid, t]`、`P_pv_act[uid, t]`。`P_wind_curt`、`P_pv_curt` 表示未并网功率，不进入系统功率平衡，物理含义正确。

`SolutionValidator` 在求解后复核系统功率平衡时，也已把 `P_wind_act` 和 `P_pv_act` 加入供给侧。

### 5.2 ⚠ 新能源利用率约束 √（当前单分区算例）

`system.py` 使用风电、光伏的最大可用电量和实际并网电量建立联合利用率下限。对当前分区 $r$，程序约束为：

$$\sum_t\left(\sum_iP_{i,t}^{wind}+\sum_jP_{j,t}^{pv}\right)\Delta t
\ge
\eta^{RE}\sum_t\left(\sum_iP_{i,t}^{wind,avail}+\sum_jP_{j,t}^{pv,avail}\right)\Delta t$$

Python 约束名为 `re_utilization_<zone_id>`，当前 JSON 的 `system.static.re_utilization_target=0.95`。风光最大可用电量为 3,029,613.5116 万千瓦时，因此约束要求实际消纳电量不少于 2,878,132.8360 万千瓦时。

当前 JSON 仅有“海南”一个分区，逐分区约束与省级汇总约束等价。如果以后同一省份包含多个分区，当前程序会要求每个分区分别达到 95%，而不是只要求全省风光合计达到 95%；届时需要根据 Word 的正式口径决定是否改为跨分区汇总。

### 5.3 备用约束衔接

Word 2.3.1、2.3.2 未给独立风电、光伏定义旋转备用变量，当前 `renewable.py` 也不创建风光备用变量。风光实际出力仅受最大可用功率和系统消纳约束限制，不将未利用的风光功率作为常规热备用计入系统备用，符合当前模型边界。

## 6. 成本与系统目标函数对照 √

> 判定标记与约束对照相同：`√` 表示当前 Python 实现与 Word 一致或数学等价；`×` 表示不一致，需要整改。

### 6.1 风电固定运行维护成本 √（当前全年算例）

Word 2.3.1“风电出力模型—运行成本—固定运行维护成本”：

$$C_{wind}^{om}=\sum_i c_i^{wind,om}P_i^{wind,N}$$

Python 对每个风电场站计算 `om_cost * p_nom`，且在时段循环外只计取一次。当前两个风电场站的固定运维成本为：

$$19\times25+438\times25=11,425\ \text{万元}$$

### 6.2 风电弃风惩罚成本 √

Word 2.3.1“风电出力模型—运行成本—弃风惩罚成本”：

$$C_{wind}^{curt}=\sum_i\sum_t c_i^{wind,curt}P_{i,t}^{wind,curt}\Delta t$$

Python 在场站、时段循环中累加 `P_wind_curt[uid, t] * curt_penalty * dt`，与 Word 一致。

### 6.3 光伏固定运行维护成本 √（当前全年算例）

Word 2.3.2“光伏出力模型—运行成本—固定运行维护成本”：

$$C_{pv}^{om}=\sum_i c_i^{pv,om}P_i^{pv,N}$$

Python 对每个光伏场站计算 `om_cost * p_nom`。当前光伏固定运维成本为：

$$1,166\times18=20,988\ \text{万元}$$

### 6.4 光伏弃光惩罚成本 √

Word 2.3.2“光伏出力模型—运行成本—弃光惩罚成本”：

$$C_{pv}^{curt}=\sum_i\sum_t c_i^{pv,curt}P_{i,t}^{pv,curt}\Delta t$$

Python 在场站、时段循环中累加 `P_pv_curt[uid, t] * curt_penalty * dt`，与 Word 一致。

### 6.5 目标函数组装顺序 √

`build_renewable()` 返回的成本表达式为：

$$C_{RE}=C_{wind}^{om}+C_{wind}^{curt}+C_{pv}^{om}+C_{pv}^{curt}$$

当前 JSON 的风光固定运维成本合计为：

$$11,425+20,988=32,413\ \text{万元}$$

`main.py` 将该表达式加入 `cost_expressions`，所有电源、储能和负荷侧模型构建完成后，再由 `build_objective()` 汇总并设置系统总成本最小化目标。风光弃电惩罚因此会与其他系统运行成本共同影响最优调度。

当前算例覆盖全年 8760 小时，年固定运维单价直接计入与业务口径一致。如果以后将模型用于独立短周期求解，需要另行明确固定运维成本是否按 $T\Delta t/8760$ 折算；当前代码不折算。

## 7. 输出结果对照

> 判定口径：模型中存在对应决策变量的，属于“直接输出”；没有独立变量但可由输入或求解变量准确计算的，属于“派生输出”，仍判定为 `√`；结果汇总程序的字段或单位与实际不一致的，判定为 `×`。

| # | Word 模型结果 | 当前模型对应 | 结果 | 理解 |
| --- | --- | --- | --- | --- |
| 1 | 风电实际并网功率 | `P_wind_act[(uid, t)]` | √ | 直接决策变量，可输出场站逐时值，也可按分区汇总 |
| 2 | 弃风功率 | `P_wind_curt[(uid, t)]` | √ | 直接决策变量 |
| 3 | 光伏实际并网功率 | `P_pv_act[(uid, t)]` | √ | 直接决策变量，可输出场站逐时值，也可按分区汇总 |
| 4 | 弃光功率 | `P_pv_curt[(uid, t)]` | √ | 直接决策变量 |
| △5 | 风电实际发电量、弃风电量 | 对相应功率乘 $\Delta t$ 后求和 | √ | 可按场站、分区或全系统准确派生 |
| △6 | 光伏实际发电量、弃光电量 | 对相应功率乘 $\Delta t$ 后求和 | √ | 可按场站、分区或全系统准确派生 |
| △7 | 风光利用率 | 实际风光电量 ÷ 最大可用风光电量 | √ | 可由输入和求解变量准确派生 |
| △8 | 固定运维成本 | 装机容量 × 固定运维单价 | √ | 可由 JSON 静态参数准确计算 |
| △9 | 弃风、弃光惩罚成本 | 弃电功率 × $\Delta t$ × 惩罚单价 | √ | 可由求解变量和 JSON 参数准确计算 |
| ⚠10 | `Reporter` 风光电量汇总 | `total_*_gwh` | × | 字段名表示 GWh，但当前换算结果实际为亿千瓦时 |

功率和电量的单位换算如下：

- Python 功率单位为万千瓦，换算为 MW 时数值乘以 10。
- Python 电量单位为万千瓦时，换算为 MWh 时数值乘以 10。
- 万千瓦时换算为 GWh 时数值应除以 100。
- 万千瓦时换算为亿千瓦时时数值应除以 10,000。
- Python 成本单位为万元，换算为元时数值乘以 10,000。

`reporter.py` 当前执行 `val * dt / 10000.0`，注释写的是“万千瓦时 → 亿千瓦时”，计算本身与注释一致，但结果字段使用 `_gwh`。后续应二选一：若保留 `_gwh` 字段名，则除数改为 100；若保留除数 10,000，则字段名改为能明确表达“亿千瓦时”的名称。

## 8. 校验记录

- 当前 JSON：2030 年、8760 小时、1 小时时间步长，包含 2 个风电场站和 1 个光伏场站，新能源利用率目标为 95%。
- 按当前 JSON 单独构建风光模块时，变量数为 52,560：风电实际出力和弃风变量共 35,040，光伏实际出力和弃光变量共 17,520。
- 风光模块自身的出力分解约束数为 26,280：风电 17,520 条，光伏 8,760 条。变量非负性由变量下界实现，不计入线性约束条数。
- 24 小时截面对应 144 个变量、72 条出力分解约束；系统利用率约束和网络功率平衡属于系统模块，不计入上述风光模块数量。
- 当前 JSON 风光专项数据校验已通过，包括曲线长度、非负性和最大可用功率不超过装机容量等检查。
- `tests/models/test_renewable.py` 覆盖了 `available_t` 有名值口径、$\Delta t$ 对弃电成本的影响、实际出力与弃电功率平衡，以及可用功率超过装机容量时拒绝输入；2026-11-07 实测 `2 passed`。
- 测试场景将风光实际出力固定为 0 后，全部可用功率转为弃电功率，目标函数为 88 万元，与固定运维成本及按 0.5 小时时间步长计算的弃电惩罚成本之和一致。

## 9. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 高 | 风光电量汇总单位 | `reporter.py` 字段名为 `_gwh`，数值却按亿千瓦时换算 | 统一字段名称和换算除数，避免结果被放大或缩小 100 倍理解 |
| 中 | 风光出力分解结果复核 | `SolutionValidator` 复核功率平衡，但未逐场站检查 $P^{act}+P^{curt}=P^{avail}$ | 增加逐场站、逐时残差校验，并同时检查变量非负性 |
| 中 | 多分区新能源利用率 | 当前对每个 `zone_id` 分别建立利用率下限；单分区算例无差异 | 若业务口径为省级目标，多分区时改为全省汇总后建立一条约束 |
| 中 | 多分区场站索引 | 变量键使用 `(uid, t)`，依赖风电、光伏场站 `uid` 在所有分区全局唯一 | 明确 `uid` 全局唯一规则，或将 `zone_id` 纳入变量索引和约束名 |
| 低 | 短周期固定运维成本 | 当前按全年固定运维成本计取，8760 小时算例正确 | 若支持短周期独立求解，明确是否按仿真时长折算 |
| 说明项 | Word 与 Python 建模粒度 | Word 为省份/分区级，Python 为场站级 | 保留场站级实现，并通过本文件中的聚合关系解释数学等价性 |
| 说明项 | 最大可用功率口径 | 当前 `available_t` 为万千瓦有名值 | 保持现有字段语义，不改为标幺值，也不再乘装机容量 |
