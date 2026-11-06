clear;
clc;
close all;
tic;

%% 一、输入数据
% -------------------- 1.1 文件、时间及本轮计算设置 --------------------
projectDir = fileparts(mfilename('fullpath')); % 自动定位本脚本目录，整个文件夹可移动
inputDir = projectDir;                      % 直接读取与本脚本同级的三份Excel表格
unitFile = fullfile(inputDir, '分区机组信息表.xlsx');
profileFile = fullfile(inputDir, '运行数据.xlsx');
systemFile = fullfile(inputDir, '算例系统参数.xlsx');
exportExcelResults = true;                % true导出“模型输出结果_逐小时.xlsx”（首页设备汇总+明细页）；false关闭Excel输出

startTime = datetime(2030, 1, 1, 0, 0, 0); % 仿真起始时刻，按整小时设置
hydrologyScenario = "枯水年";             % 可改为源表另一个水文情景：枯水年
T = 1440;                                % 四版统一仿真小时数，可改为168、720或8760
% 连续仿真下一周期时，填上次结果目录中的“煤电检修接续状态.mat”，并将startTime改为其NextTime。
% 空字符串表示新建年度情景，假定此前没有煤电检修；不能用空值代替中途接续。
coalMaintenanceStateFile = '';             % 接续文件绝对路径或相对当前目录路径
Delta_t = 1;                             % 单个时段长度，h
Time = startTime + hours((0:T-1)');        % 每个时段的起点

% 分区供暖日历：Enabled=0为全年非供暖；=1按起止月日切换，起止日均包含。
% 供暖起止日由输入表读取；起始月日晚于结束月日表示跨年供暖期。
heatingData = readtable(unitFile,'Sheet','供暖期设置','VariableNamingRule','preserve');
heatingZone = string(heatingData.ZoneID);
calendarDay = (100*month(Time)+day(Time))';
isHeatingPeriod = false(height(heatingData),T); % 行为分区，列为仿真小时
for z = 1:height(heatingData)
    if heatingData.Enabled(z)==0, continue; end
    firstDay = 100*heatingData.StartMonth(z)+heatingData.StartDay(z);
    lastDay = 100*heatingData.EndMonth(z)+heatingData.EndDay(z);
    if firstDay<=lastDay
        isHeatingPeriod(z,:) = calendarDay>=firstDay & calendarDay<=lastDay;
    else
        isHeatingPeriod(z,:) = calendarDay>=firstDay | calendarDay<=lastDay;
    end
end

useInterprovincial = false;               % 省间互济：需两端省份完整输入
useFixedTransfer = false;                 % 是否计入既定跨区送电
useDemandResponse = true;                 % true启用企业需求响应；false关闭转移、削减及固定费用
% 系统备用下限开关：关闭下限时，设备备用能力、非负及检修限制仍保留。
useHotReserveRequirement = false;          % true开启热备用最低要求；false关闭
useColdReserveRequirement = false;         % true开启冷备用最低要求；false关闭
solverName = 'gurobi';
% 快速版参数：确定性工作量控制窗口搜索；最终LP不再进行全周期整数搜索。
% 每窗只求截断子模型：[窗口首-回看, 窗口末+前瞻]内变量可调，其余按当前全周期解代入。
quickWindowHours = 72;                     % 每窗整数决策小时数
quickStepHours = 48;                       % 每次确定前48小时，后24小时下窗重排
quickLookaheadHours = 72;                  % 前瞻：连续变量可调、整数松弛；宜不小于最长最小开停机时间
quickBackHours = 24;                       % 回看：已定状态小时的连续变量（SOC、爬坡端点）仍可调
quickWindowWork = 120;                     % 每窗最低工作量，实际按子模型占全周期比例自适应放大
quickWindowGap = 0.015;                    % 窗口状态计划允许1.5%间隙（按窗口内局部成本计算）
quickRetryFactors = [1 3 9];              % 截断子模型逐级增加预算；第3次释放上一执行段；仍失败回退全周期模型
quickReleaseSegments = true;              % 启停等状态定后，逐窗重选煤电分段状态z_th再做最终LP
quickSegmentGap = 0.015;                   % 分段重选窗口间隙
quickLPMethod = 2;                        % 全周期LP算法：2障碍法+交叉，1对偶单纯形，-1并发
quickResume = true;                       % 输入/代码相同则自动续算；false从头开始
quickStopAfterWindows = inf;              % 仅测试用；正常全年运行保持inf
solverThreads = 1;                        % 全年降低并行内存压力
solverSeed = 0;
assert(quickStepHours>0 && quickStepHours<=quickWindowHours);
assert(quickLookaheadHours>=0 && quickBackHours>=0);

% 直接按表头读取，不调用数据审查，不补造缺失列。
% 浅黄色为可编辑输入；已补数参数的来源、口径和假设见表内说明，空白不自动当作0。
% 所有已实现模型直接参加求解，输入说明见文件开头。

% -------------------- 1.2 系统经济参数 --------------------
% 算例系统参数.xlsx / 系统参数：Parameter、Value两列，货币统一为元。
% 机组表成本乘costScale转为元；惩罚成本直接采用元/万千瓦时。
systemData = readtable(systemFile, 'Sheet', '系统参数', 'VariableNamingRule', 'preserve');
parameter = string(systemData.Parameter);
costScale = systemData.Value(parameter == "costScaleToYuan");
fixedCostReferenceHours = systemData.Value(parameter == "fixedCostReferenceHours");
fixedCostPeriodRatio = T*Delta_t/fixedCostReferenceHours; % 基准期固定费用折算到本次小时数
fixedCostScale = costScale*fixedCostPeriodRatio;         % 基准期原货币 → 本周期元
c_shed = systemData.Value(parameter == "shedCost");
c_wind_curt = systemData.Value(parameter == "windCurtCost");
c_pv_curt = systemData.Value(parameter == "pvCurtCost");

% 除煤电外，检修仍读取外生计划；煤电只读取工期并在运行模型中优化安排。
maintenanceData = readtable(unitFile, 'Sheet', '检修计划', 'VariableNamingRule', 'preserve');
maintenanceData = maintenanceData(maintenanceData.Enabled == 1, :);
if isnumeric(maintenanceData.StartTime)
    maintenanceData.StartTime = datetime(maintenanceData.StartTime, 'ConvertFrom', 'excel');
    maintenanceData.EndTime = datetime(maintenanceData.EndTime, 'ConvertFrom', 'excel');
end

% -------------------- 1.3 煤电输入 --------------------
thData = readtable(unitFile, 'Sheet', '煤电', 'VariableNamingRule', 'preserve');
N_th = height(thData);                         % 机组台数
zone_th = string(thData.AreaID); % 所属分区编号
P_th_rated = thData.CAP;             % 额定容量用于固定运维，万千瓦
P_th_max = P_th_rated.*(1-thData.DERATE_RATE); % 代码计算受阻后最大出力，万千瓦；输入只填装机容量和受阻率
c_th_FOM = fixedCostScale * thData.FOM_COST_PERIOD; % 本周期元/万千瓦

% 两期出力率均以额定容量CAP为基准，不能再乘受阻后的容量。
[~, heatingIndex_th] = ismember(zone_th,heatingZone);
% 按字段名读取CAP和两期最小出力率。
% 按英文列名读取，列位置调整不改变数值；两期出力率乘额定容量换算为万千瓦。
P_th_min_heating = P_th_rated.*thData.MIN_RATIO_HEATING;
P_th_min_nonheating = P_th_rated.*thData.MIN_RATIO_NONHEATING;
P_th_min = repmat(P_th_min_nonheating,1,T) + ...
    (P_th_min_heating-P_th_min_nonheating).*isHeatingPeriod(heatingIndex_th,:); % 机组×时段，万千瓦

u_th_0 = thData.INIT_STATUS;                 % 周期前运行状态，0/1
c_th_start = costScale * thData.COST_START_UP; % 单次启动成本，元
c_th_stop = costScale * thData.COST_SHUT_DOWN; % 单次停机成本，元

a_th = costScale * thData.COST_A;           % 燃料成本二次项系数
b_th = costScale * thData.COST_B;           % 燃料成本一次项系数
c_th = costScale * thData.COST_C;           % 燃料成本常数项，运行时计入
% PDF 2.1.1：五段、六节点；每行对应一台煤电机组。
% 成本曲线覆盖两期可行出力范围，实际季节下限另由P_th_min逐时约束。
P_th_node_min = min(P_th_min_heating,P_th_min_nonheating);
P_th_node = P_th_node_min + (P_th_max-P_th_node_min) * (0:5)/5;
F_th_node = a_th .* P_th_node.^2 + b_th .* P_th_node + c_th;
T_th_up = thData.MIN_UP_TIME;           % 最小连续开机小时数
T_th_down = thData.MIN_DOWN_TIME;       % 最小连续停机小时数
T_th_initial = thData.INIT_HOURS;      % 周期前已保持初始状态的小时数

P_th_0 = thData.INIT_POWER;              % 周期前功率，万千瓦
RU_th = thData.RAMP_LIMIT_UP;            % 正常向上爬坡，万千瓦/时段
RD_th = thData.RAMP_LIMIT_DOWN;          % 正常向下爬坡，万千瓦/时段

SU_th = thData.START_RAMP;              % 启动允许功率变化，万千瓦/时段
SD_th = thData.STOP_RAMP;               % 停机允许功率变化，万千瓦/时段

% 煤电年度检修工期由前置模型确定，开始时间由本运行模型优化。
% 工期保持真实天数；供暖机组整个检修区间均须处于非供暖期。
isHeatingUnit_th = thData.HEATING_UNIT==1;
assert(all(ismember(thData.HEATING_UNIT,[0 1])),'HEATING_UNIT只能填0或1。');
assert(all(thData.MAINT_YEAR==year(Time(1))),'煤电检修工期年度与仿真年度不一致。');
assert(year(Time(end))==year(Time(1)),'煤电检修优化请在单个自然年内仿真。');
assert(all(isfinite(thData.MAINT_DAYS) & thData.MAINT_DAYS>=0),'年度检修天数必须为非负数。');
HeatingMustRun_th = repmat(isHeatingUnit_th,1,T) & isHeatingPeriod(heatingIndex_th,:);
annualStart = datetime(year(Time(1)),1,1);
annualEnd = datetime(year(Time(1))+1,1,1);
annualHours = hours(annualEnd-annualStart);
annualTime = annualStart+hours((0:annualHours-1)');
annualCalendarDay = (100*month(annualTime)+day(annualTime))';
annualHeating = false(height(heatingData),annualHours);
for z=1:height(heatingData)
    if heatingData.Enabled(z)==0, continue; end
    firstDay=100*heatingData.StartMonth(z)+heatingData.StartDay(z);
    lastDay=100*heatingData.EndMonth(z)+heatingData.EndDay(z);
    if firstDay<=lastDay
        annualHeating(z,:)=annualCalendarDay>=firstDay & annualCalendarDay<=lastDay;
    else
        annualHeating(z,:)=annualCalendarDay>=firstDay | annualCalendarDay<=lastDay;
    end
end
% 真实检修工期不按仿真周期折算，可跨本次结束时刻，但不得超过年度第8760小时。
assert(Delta_t==1,'当前煤电接续按1小时步长实现。');
annualHours=min(8760,hours(datetime(year(Time(1))+1,1,1)-annualStart));
annualEnd=annualStart+hours(annualHours);
assert(Time(end)+hours(Delta_t)<=annualEnd,'仿真结束时间不能超过年度第8760小时。');
annualHeating=annualHeating(:,1:annualHours);
L_th_maintenance=ceil(24*thData.MAINT_DAYS/Delta_t); % 完整真实工期，不随T变化
coalPeriodFirst=hours(Time(1)-annualStart)+1;
coalPeriodLast=coalPeriodFirst+T-1;
coalPreviousStart=NaT(N_th,1);coalPreviousEnd=NaT(N_th,1);
coalStartedBefore=false(N_th,1);
coalCarryRemaining=zeros(N_th,1);
if strlength(string(coalMaintenanceStateFile))>0
    assert(isfile(coalMaintenanceStateFile),'找不到煤电检修接续状态文件。');
    previousCoal=load(coalMaintenanceStateFile,'CoalMaintenanceCarry');
    assert(isfield(previousCoal,'CoalMaintenanceCarry'),'所选文件不是煤电检修接续文件。');
    previousCoal=previousCoal.CoalMaintenanceCarry;
    assert(previousCoal.Version==2 && previousCoal.Year==year(Time(1)), '煤电接续版本或年度不匹配。');
    assert(previousCoal.NextTime==Time(1),'本次startTime必须等于接续文件的NextTime，不能跳过或重叠时段。');
    [matched,coalOrder]=ismember(string(thData.UnitKey),string(previousCoal.UnitKey));
    assert(all(matched) && numel(previousCoal.UnitKey)==N_th,'煤电接续机组标识不一致。');
    assert(isequal(thData.MAINT_DAYS,previousCoal.MaintenanceDays(coalOrder)) && ...
        isequal(isHeatingUnit_th,previousCoal.HeatingUnit(coalOrder)),'接续时不能改变年度检修工期或供暖标识。');
    heatingFields={'ZoneID','Enabled','StartMonth','StartDay','EndMonth','EndDay'};
    assert(isequal(heatingData(:,heatingFields),previousCoal.HeatingCalendar(:,heatingFields)),'接续时供暖日历已改变，请重新建立年度情景。');
    coalPreviousStart=previousCoal.StartTime(coalOrder);
    coalPreviousEnd=previousCoal.EndTime(coalOrder);
    coalStartedBefore=~isnat(coalPreviousStart);
    assert(all(coalPreviousStart(coalStartedBefore)<Time(1)),'接续文件包含尚未开始的检修。');
    assert(all(coalPreviousEnd(coalStartedBefore)<=annualEnd),'接续检修超过年度上限。');
    assert(all(hours(coalPreviousEnd(coalStartedBefore)-coalPreviousStart(coalStartedBefore))== ...
        L_th_maintenance(coalStartedBefore)*Delta_t),'接续文件的检修起止时间与真实工期不符。');
    coalCarryRemaining(coalStartedBefore)=max(0,hours(coalPreviousEnd(coalStartedBefore)-Time(1))/Delta_t);
    assert(isequal(coalCarryRemaining,previousCoal.RemainingHours(coalOrder)/Delta_t),'接续文件剩余工期不一致。');
    u_th_0=previousCoal.UnitOn(coalOrder);
    P_th_0=previousCoal.Power(coalOrder);
    T_th_initial=previousCoal.StateHours(coalOrder);
end
coalCarryMask=(1:T)<=coalCarryRemaining;
coalAllowedStart=false(N_th,T);
coalMustStart=false(N_th,1);
coalLatestStart=NaT(N_th,1);
for i=1:N_th
    L=L_th_maintenance(i);
    if L==0,continue;end
    % 全年检查完整区间，不能仅检查本次窗口内的供暖状态。
    allowed=1:max(0,annualHours-L+1);
    if isHeatingUnit_th(i)
        prefix=[0,cumsum(annualHeating(heatingIndex_th(i),:))];
        allowed=allowed(prefix(allowed+L)-prefix(allowed)==0);
    end
    assert(~isempty(allowed),'煤电%s的真实工期无法在年度内连续安排。',char(string(thData.UnitKey(i))));
    coalLatestStart(i)=annualStart+hours(allowed(end)-1);
    if coalStartedBefore(i)
        oldStart=hours(coalPreviousStart(i)-annualStart)+1;
        assert(ismember(oldStart,allowed),'已开始的检修区间与年度或供暖边界冲突。');
        continue;
    end
    assert(allowed(end)>=coalPeriodFirst,'煤电%s已错过年度最晚检修时间；请从更早时刻开始或读取有效接续文件。',char(string(thData.UnitKey(i))));
    coalAllowedStart(i,:)=ismember(coalPeriodFirst:coalPeriodLast,allowed);
    % 未到最晚开始时间可暂缓；最晚开始时间落在本周期时必须启动一次。
    coalMustStart(i)=allowed(end)<=coalPeriodLast;
end

% 煤电六节点排放速率及污染物因子。
coalEmissionData = readtable(systemFile, 'Sheet', '煤电碳排节点', 'VariableNamingRule', 'preserve');
CO2_th_node = nan(N_th,6);                 % t/h，对应P_th_node的六个节点
for i = 1:N_th
    emissionRows = coalEmissionData(string(coalEmissionData.UnitKey)==string(thData.UnitKey(i)),:);
    [~, nodeOrder] = ismember((0:5)', emissionRows.NodeIndex);
    % 碳排节点显式读取出力坐标，调整两期最小出力时不改变原曲线坐标。
    oldPowerNodes = emissionRows.Power_W10k(nodeOrder)';
    % 在原节点上插值；低于原区间时按最低段线性外推，正式曲线需同步更新碳排输入。
    CO2_th_node(i,:) = interp1(oldPowerNodes,emissionRows.CO2Rate_t_h(nodeOrder)', ...
        P_th_node(i,:),'linear','extrap');
end
SO2_th_factor = thData.SO2_FACTOR;          % t/万千瓦时
NOX_th_factor = thData.NOX_FACTOR;
dust_th_factor = thData.DUST_FACTOR;

% -------------------- 1.4 气电输入 --------------------
gasData = readtable(unitFile, 'Sheet', '气电', 'VariableNamingRule', 'preserve');
N_gas = height(gasData);                         % 机组台数
zone_gas = string(gasData.AreaID); % 所属分区编号
P_gas_rated = gasData.CAP;             % 额定容量用于固定运维，万千瓦
P_gas_max = P_gas_rated.*(1-gasData.DERATE_RATE); % 代码计算受阻后最大出力，万千瓦；输入只填装机容量和受阻率
m_gas = zeros(N_gas, T);                        % 检修输入：1检修，0可用
c_gas_FOM = fixedCostScale * gasData.FOM_COST_PERIOD; % 本周期元/万千瓦

[~, heatingIndex_gas] = ismember(zone_gas,heatingZone);
isHeatingUnit_gas=gasData.HEATING_UNIT==1;
assert(all(ismember(gasData.HEATING_UNIT,[0 1])),'气电HEATING_UNIT只能填0或1。');
HeatingMustRun_gas=repmat(isHeatingUnit_gas,1,T) & isHeatingPeriod(heatingIndex_gas,:);
P_gas_min_heating = P_gas_rated.*gasData.MIN_RATIO_HEATING;
P_gas_min_nonheating = P_gas_rated.*gasData.MIN_RATIO_NONHEATING;
P_gas_min = repmat(P_gas_min_nonheating,1,T) + ...
    (P_gas_min_heating-P_gas_min_nonheating).*isHeatingPeriod(heatingIndex_gas,:); % 机组×时段，万千瓦

u_gas_0 = gasData.INIT_STATUS;                 % 周期前运行状态，0/1
c_gas_start = costScale * gasData.COST_START_UP; % 单次启动成本，元
c_gas_stop = costScale * gasData.COST_SHUT_DOWN; % 单次停机成本，元

c_gas_gen = costScale * gasData.GEN_COST;       % PDF线性单位发电成本，元/万千瓦时

P_gas_0 = gasData.INIT_POWER;              % 周期前功率，万千瓦
RU_gas = gasData.RAMP_LIMIT_UP;            % 正常向上爬坡，万千瓦/时段
RD_gas = gasData.RAMP_LIMIT_DOWN;          % 正常向下爬坡，万千瓦/时段

SU_gas = gasData.START_RAMP;              % 启动允许功率变化，万千瓦/时段
SD_gas = gasData.STOP_RAMP;               % 停机允许功率变化，万千瓦/时段

T_gas_initial = gasData.INIT_HOURS; % 先读初态，检修衔接时再按已停机小时覆盖
plan_gas = maintenanceData(string(maintenanceData.Type) == "气电", :);
for j = 1:height(plan_gas)
    i = find(string(gasData.UnitKey) == string(plan_gas.UnitKey(j)));
    periods = Time >= plan_gas.StartTime(j) & Time < plan_gas.EndTime(j);
    m_gas(i, periods) = 1;
    if Time(1)-hours(1)>=plan_gas.StartTime(j) && Time(1)-hours(1)<plan_gas.EndTime(j)
        u_gas_0(i) = 0;
        P_gas_0(i) = 0;
        T_gas_initial(i) = hours(Time(1)-plan_gas.StartTime(j));
    end
end

% 气电排放因子及最小开停机时间。
CO2_gas_factor = gasData.CO2_FACTOR;
T_gas_up = gasData.MIN_UP_TIME;
T_gas_down = gasData.MIN_DOWN_TIME;


% -------------------- 1.5 抽水蓄能输入 --------------------
psData = readtable(unitFile, 'Sheet', '抽水蓄能', 'VariableNamingRule', 'preserve');
N_ps = height(psData);                         % 机组台数
zone_ps = string(psData.AreaID); % 所属分区编号
P_ps_max = psData.CAP;                        % 单机额定容量，万千瓦
m_ps = zeros(N_ps, T);                        % 检修输入：1检修，0可用
c_ps_FOM = fixedCostScale * psData.FOM_COST_PERIOD; % 本周期元/万千瓦

% 抽水功率按从电网吸收的正值定义，旧MIN_POWER_CHARGE负值不直接用作下限。
P_ps_pump_min = psData.PUMP_MIN_W10k;         % 抽水功率下限，万千瓦
P_ps_pump_max = psData.MAX_POWER_CHARGE;    % 抽水功率上限，万千瓦
eta_ps_gen = psData.GEN_AFFI_FACTOR;        % 发电效率，0至1
eta_ps_pump = psData.CHAEGE_AFFI_FACTOR;    % 抽水效率，沿用原表列名拼写
E_ps_max = psData.ENERGY_W10KWH;               % 单机对应等效水库能量容量，万千瓦时
SOC_ps_min = psData.SOC_MIN;               % SOC下限
SOC_ps_max = psData.SOC_MAX;               % SOC上限

plan_ps = maintenanceData(string(maintenanceData.Type) == "抽水蓄能", :);
for j = 1:height(plan_ps)
    i = string(psData.UnitKey) == string(plan_ps.UnitKey(j));
    periods = Time >= plan_ps.StartTime(j) & Time < plan_ps.EndTime(j);
    m_ps(i, periods) = 1;
end

% -------------------- 1.6 核电输入 --------------------
nucData = readtable(unitFile, 'Sheet', '核电', 'VariableNamingRule', 'preserve');
N_nuc = height(nucData);                         % 机组台数
zone_nuc = string(nucData.AreaID); % 所属分区编号
P_nuc_max = nucData.CAP;                        % 单机额定容量，万千瓦
m_nuc = zeros(N_nuc, T);                        % 检修输入：1检修，0可用
c_nuc_FOM = fixedCostScale * nucData.FOM_COST_PERIOD; % 本周期元/万千瓦

P_nuc_min = nucData.MIN_POWER_GEN;          % 单机最小技术出力，万千瓦

c_nuc_gen = costScale * nucData.GEN_COST;       % PDF线性单位发电成本，元/万千瓦时

P_nuc_0 = nucData.INIT_POWER;              % 周期前功率，万千瓦
RU_nuc = nucData.RAMP_LIMIT_UP;            % 正常向上爬坡，万千瓦/时段
RD_nuc = nucData.RAMP_LIMIT_DOWN;          % 正常向下爬坡，万千瓦/时段

m_nuc_0 = nucData.INIT_MAINTENANCE;      % 周期前检修状态，0/1

plan_nuc = maintenanceData(string(maintenanceData.Type) == "核电", :);
for j = 1:height(plan_nuc)
    i = string(nucData.UnitKey) == string(plan_nuc.UnitKey(j));
    periods = Time >= plan_nuc.StartTime(j) & Time < plan_nuc.EndTime(j);
    m_nuc(i, periods) = 1;
    if Time(1)-hours(1)>=plan_nuc.StartTime(j) && Time(1)-hours(1)<plan_nuc.EndTime(j)
        m_nuc_0(i) = 1;
        P_nuc_0(i) = 0;
    end
end

% 满发情景：最小出力等于容量表示非检修时段固定满发。
% 此情景假定期初已满发，避免历史50%初始值与首小时爬坡发生矛盾。
% 检修中的期初状态仍为0；部分负荷模式仍使用表内INIT_POWER。
nucFullOutput = abs(P_nuc_min-P_nuc_max)<=1e-8 & P_nuc_max>0;
P_nuc_0(nucFullOutput & m_nuc_0==0) = P_nuc_max(nucFullOutput & m_nuc_0==0);

% -------------------- 1.7 生物质输入 --------------------
bioData = readtable(unitFile, 'Sheet', '生物质', 'VariableNamingRule', 'preserve');
N_bio = height(bioData);                         % 机组台数
zone_bio = string(bioData.AreaID); % 所属分区编号
P_bio_rated = bioData.CAP;             % 额定容量用于固定运维，万千瓦
P_bio_max = P_bio_rated.*(1-bioData.DERATE_RATE); % 代码计算受阻后最大出力，万千瓦；输入只填装机容量和受阻率
m_bio = zeros(N_bio, T);                        % 检修输入：1检修，0可用
c_bio_FOM = fixedCostScale * bioData.FOM_COST_PERIOD; % 本周期元/万千瓦

[~, heatingIndex_bio] = ismember(zone_bio,heatingZone);
P_bio_min_heating = P_bio_rated.*bioData.MIN_RATIO_HEATING;
P_bio_min_nonheating = P_bio_rated.*bioData.MIN_RATIO_NONHEATING;
P_bio_min = repmat(P_bio_min_nonheating,1,T) + ...
    (P_bio_min_heating-P_bio_min_nonheating).*isHeatingPeriod(heatingIndex_bio,:); % 机组×时段，万千瓦

c_bio_gen = costScale * bioData.GEN_COST;       % PDF线性单位发电成本，元/万千瓦时

% 生物质不设爬坡，仅承接启停状态和已持续的小时数。
u_bio_0=bioData.INIT_STATUS;
T_bio_initial=bioData.INIT_HOURS;
T_bio_up=bioData.MIN_UP_TIME;T_bio_down=bioData.MIN_DOWN_TIME;
c_bio_start=costScale*bioData.COST_START_UP;c_bio_stop=costScale*bioData.COST_SHUT_DOWN;
isHeatingUnit_bio=bioData.HEATING_UNIT==1;
assert(all(ismember(bioData.HEATING_UNIT,[0 1])) && all(ismember(u_bio_0,[0 1])),'生物质供暖和初态标识必须为0或1。');
assert(all(T_bio_up>=1 & T_bio_down>=1 & T_bio_up==round(T_bio_up) & T_bio_down==round(T_bio_down)),'生物质最小开停机时间须为正整数小时。');
HeatingMustRun_bio=repmat(isHeatingUnit_bio,1,T) & isHeatingPeriod(heatingIndex_bio,:);

plan_bio = maintenanceData(string(maintenanceData.Type) == "生物质", :);
for j = 1:height(plan_bio)
    i = string(bioData.UnitKey) == string(plan_bio.UnitKey(j));
    periods = Time >= plan_bio.StartTime(j) & Time < plan_bio.EndTime(j);
    m_bio(i, periods) = 1;
    if Time(1)-hours(1)>=plan_bio.StartTime(j) && Time(1)-hours(1)<plan_bio.EndTime(j)
        u_bio_0(i) = 0;
        T_bio_initial(i) = hours(Time(1)-plan_bio.StartTime(j));
    end
end

E_bio_limit = bioData.ENERGY_LIMIT_W10KWH;     % 本次可用发电量预算，全年时填年上限

% -------------------- 1.8 风电输入 --------------------
% 机组输入仅保留“陆上风电”和“海上风电”两页，分别读取装机与容量因子。
% 不再读取合并“风电”输入页；windData仅用于模型内部汇总，不重复计入装机。
windOnData = readtable(unitFile,'Sheet','陆上风电','VariableNamingRule','preserve');
windOffData = readtable(unitFile,'Sheet','海上风电','VariableNamingRule','preserve');
windOnCurve = readtable(profileFile,'Sheet','陆上风电','VariableNamingRule','preserve');
windOffCurve = readtable(profileFile,'Sheet','海上风电','VariableNamingRule','preserve');
windData = [windOnData;windOffData];
zone_wind = string(windData.('分区编号'));
name_wind = string(windData.('分区名称'));
W_capacity = windData.('装机容量_W10k');       % 表内各分区风电装机，万千瓦
c_wind_FOM = fixedCostScale * windData.FOM_COST_PERIOD;

% -------------------- 1.9 光伏输入 --------------------
pvData = readtable(unitFile, 'Sheet', '光伏', 'VariableNamingRule', 'preserve');
pvCurve = readtable(profileFile, 'Sheet', '光伏', 'VariableNamingRule', 'preserve');
zone_pv = string(pvData.('分区编号'));
name_pv = string(pvData.('分区名称'));
PV_capacity = pvData.('装机容量_W10k');         % 表内各分区光伏装机，万千瓦
c_pv_FOM = fixedCostScale * pvData.FOM_COST_PERIOD;

% -------------------- 1.10 负荷与曲线时间输入 --------------------
loadData = readtable(profileFile, 'Sheet', '负荷', 'VariableNamingRule', 'preserve');
baseData = readtable(profileFile, 'Sheet', '归一化基准', 'VariableNamingRule', 'preserve');
loadTime = loadData{:, 1};
windOnTime = windOnCurve{:,1};
windOffTime = windOffCurve{:,1};
pvTime = pvCurve{:, 1};
% Excel日期序列转换为datetime；舍入仅消除Excel浮点日期的微小整点误差。
if isnumeric(loadTime)
    loadTime = datetime(loadTime, 'ConvertFrom', 'excel');
end
if isnumeric(windOnTime)
    windOnTime = datetime(windOnTime,'ConvertFrom','excel');
end
if isnumeric(windOffTime)
    windOffTime = datetime(windOffTime,'ConvertFrom','excel');
end
if isnumeric(pvTime)
    pvTime = datetime(pvTime, 'ConvertFrom', 'excel');
end
loadTime = dateshift(loadTime, 'start', 'hour', 'nearest');
windOnTime = dateshift(windOnTime,'start','hour','nearest');
windOffTime = dateshift(windOffTime,'start','hour','nearest');
pvTime = dateshift(pvTime, 'start', 'hour', 'nearest');
[~, loadRows] = ismember(Time, loadTime);
[~, windOnRows] = ismember(Time,windOnTime);
[~, windOffRows] = ismember(Time,windOffTime);
[~, pvRows] = ismember(Time, pvTime);

% -------------------- 1.11 分区及机组-分区对应关系 --------------------
% 汇集各类机组编号，自动得到分区数；编号不必连续，也不固定为5个。
areaData = readtable(unitFile, 'Sheet', '分区表', 'VariableNamingRule', 'preserve');
AreaID = unique([string(areaData.AreaID); zone_th; zone_gas; zone_ps; zone_nuc; zone_bio; zone_wind; zone_pv], 'stable');
% 分区表包括只有水电、储能、光热、友好电站或负荷的分区，不按设备数量推定分区数。
Narea = numel(AreaID);
% 分区表统一提供编号和名称；运行曲线按名称匹配，不依赖Excel列顺序。
mapID = string(areaData.AreaID);
mapName = string(areaData.AreaName);
[~, nameIndex] = ismember(AreaID, mapID);
AreaName = mapName(nameIndex);
[~, area_th] = ismember(zone_th, AreaID);
[~, area_gas] = ismember(zone_gas, AreaID);
[~, area_ps] = ismember(zone_ps, AreaID);
[~, area_nuc] = ismember(zone_nuc, AreaID);
[~, area_bio] = ismember(zone_bio, AreaID);
[~, area_wind] = ismember(zone_wind, AreaID); % 风电分区→AreaID顺序
[~, area_pv] = ismember(zone_pv, AreaID);     % 光伏分区→AreaID顺序
A_th = sparse(area_th, (1:N_th)', ones(N_th,1), Narea, N_th);
A_gas = sparse(area_gas, (1:N_gas)', ones(N_gas,1), Narea, N_gas);
A_ps = sparse(area_ps, (1:N_ps)', ones(N_ps,1), Narea, N_ps);
A_nuc = sparse(area_nuc, (1:N_nuc)', ones(N_nuc,1), Narea, N_nuc);
A_bio = sparse(area_bio, (1:N_bio)', ones(N_bio,1), Narea, N_bio);

% -------------------- 1.12 分区风电、光伏、负荷功率 --------------------
% 风电、光伏直接采用源容量因子，不再按全年峰值重归一化；乘以分区装机容量，
% 负荷乘以“归一化基准”得到2030规划负荷万千瓦。
P_wind_on_available = zeros(Narea,T);      % 陆上风电可用功率，万千瓦
P_wind_off_available = zeros(Narea,T);     % 海上风电可用功率，万千瓦
P_pv_available = zeros(Narea, T);
% 统一省级/多分区负荷入口：按分区表名称匹配列，不依赖工作表列顺序。
% 输入为标幺曲线，乘各分区自己的万千瓦基准；全年矩阵同时用于仿真切片和周峰备用。
loadColumnNames = string(loadData.Properties.VariableNames);
[loadColumnFound,loadColumnIndex] = ismember(AreaName,loadColumnNames);
assert(all(loadColumnFound),'负荷表缺少分区列，请核对分区表AreaName与负荷表表头。');
assert(all(loadRows>0) && numel(unique(loadTime))==numel(loadTime), ...
    '负荷时间必须唯一，且覆盖本次全部仿真时段。');
P_load_all = zeros(Narea,height(loadData)); % 全年分区负荷，万千瓦；行顺序统一为AreaID
for r = 1:Narea
    baseMatch = string(baseData.('类型'))=="负荷" & string(baseData.('分区'))==AreaName(r);
    assert(nnz(baseMatch)==1,'归一化基准中每个分区必须且只能有一条负荷基准。');
    loadBaseW10k = baseData.('全年最大值(基准)')(baseMatch);
    loadPerUnit = loadData{:,loadColumnIndex(r)};
    assert(isnumeric(loadPerUnit) && all(isfinite(loadPerUnit)) && all(loadPerUnit>=0) ...
        && isscalar(loadBaseW10k) && isfinite(loadBaseW10k) && loadBaseW10k>=0, ...
        '负荷曲线和负荷基准必须为有限非负数值。');
    P_load_all(r,:) = loadPerUnit'*loadBaseW10k;
end
P_load = P_load_all(:,loadRows);           % 本轮负荷：分区×小时，不做平滑或强制重归一化
W_on_cap_area = zeros(Narea,1);
W_off_cap_area = zeros(Narea,1);
PV_cap_area = zeros(Narea,1); PV_cap_area(area_pv) = PV_capacity; % 分区光伏装机，万千瓦
for r = 1:Narea
    % 按分区编号匹配装机，允许某分区只有陆风或只有海风；不固定分区数量。
    W_on_cap_area(r) = sum(windOnData.('装机容量_W10k')(string(windOnData.('分区编号'))==AreaID(r)));
    W_off_cap_area(r) = sum(windOffData.('装机容量_W10k')(string(windOffData.('分区编号'))==AreaID(r)));
    if W_on_cap_area(r)>0
        P_wind_on_available(r,:) = windOnCurve{windOnRows,char(AreaName(r))}'*W_on_cap_area(r);
    end
    if W_off_cap_area(r)>0
        P_wind_off_available(r,:) = windOffCurve{windOffRows,char(AreaName(r))}'*W_off_cap_area(r);
    end
    P_pv_available(r,:) = pvCurve{pvRows, char(AreaName(r))}' * PV_cap_area(r);

end
W_cap_area = W_on_cap_area+W_off_cap_area;
P_wind_available = P_wind_on_available+P_wind_off_available; % 平衡及新能源总量口径

% -------------------- 1.13 省内断面输入 --------------------
lineData = readtable(systemFile, 'Sheet', '省内断面', 'VariableNamingRule', 'preserve');
lineData = lineData(lineData.Enabled == 1, :);
N_line = height(lineData);
[~, area_from] = ismember(string(lineData.FromArea), AreaID);
[~, area_to] = ismember(string(lineData.ToArea), AreaID);
% 参考方向：送端-1、受端+1；省内交换不改变全省功率总量。
A_line = sparse([area_from;area_to], [(1:N_line)';(1:N_line)'], ...
    [-ones(N_line,1);ones(N_line,1)], Narea, N_line);
P_line_forward = lineData.ForwardW10k;
P_line_reverse = lineData.ReverseW10k;

% -------------------- 1.14 既定跨区送电输入 --------------------
P_trans = zeros(Narea, T);                 % 正受入、负送出，输入值不参与优化
if useFixedTransfer
    transData = readtable(systemFile, 'Sheet', '跨区送电', 'VariableNamingRule', 'preserve');
    transTime = transData{:,1};
    if isnumeric(transTime)
        transTime = datetime(transTime, 'ConvertFrom', 'excel');
    end
    transTime = dateshift(transTime, 'start', 'hour', 'nearest');
    [~, transRows] = ismember(Time, transTime);
    for r = 1:Narea
        P_trans(r,:) = transData{transRows, char(AreaName(r))}';
    end
end
% -------------------- 1.15 省级参数及经济参数 --------------------
provinceData = readtable(systemFile, 'Sheet', '省级约束', 'VariableNamingRule', 'preserve');
ProvinceID = unique(string(areaData.ProvinceID(nameIndex)), 'stable');
Nprovince = numel(ProvinceID);
[~, provinceRows] = ismember(ProvinceID, string(provinceData.ProvinceID));
provinceData = provinceData(provinceRows,:);
[~, areaProvince] = ismember(string(areaData.ProvinceID(nameIndex)), ProvinceID);
A_province = sparse(areaProvince, (1:Narea)', 1, Nprovince, Narea);
reserveDuration = provinceData.ReserveDuration_h;
coldReserveRatio = provinceData.ColdReserveRatio;
hotReserveRatio = provinceData.HotReserveRatio; % 热备用下限比例，读取输入表
renewableUtilizationAnnualTarget = provinceData.RenewableUtilizationMin;
renewableUtilizationMin = renewableUtilizationAnnualTarget;
% 年度利用率目标不能逐月复制。只有覆盖完整自然年时才应用annual目标。
% 短周期采用单独的PeriodRenewableUtilizationMin（0表示不设硬下限）。
fullYearStart=datetime(year(startTime),1,1);
fullYearEnd=datetime(year(startTime)+1,1,1);
isFullCalendarYear=startTime==fullYearStart && Time(end)+hours(Delta_t)==fullYearEnd;
if ismember('RenewableUtilizationScope',provinceData.Properties.VariableNames)
    annualTargetRows=strcmpi(string(provinceData.RenewableUtilizationScope),'annual');
    if ~isFullCalendarYear
        renewableUtilizationMin(annualTargetRows)=provinceData.PeriodRenewableUtilizationMin(annualTargetRows);
        fprintf('短周期%d小时：全年新能源利用率目标保留为输入，本次使用短周期下限（0表示不设硬下限）。\n',T);
    end
end
CO2Limit = provinceData.CO2Limit_t;
c_hyd_curt = systemData.Value(parameter == "hydroCurtCost");
c_CO2 = systemData.Value(parameter == "co2Price");
c_SO2 = systemData.Value(parameter == "so2Price");
c_NOX = systemData.Value(parameter == "noxPrice");
c_dust = systemData.Value(parameter == "dustPrice");

% -------------------- 1.16 电化学储能输入 --------------------
esData = readtable(unitFile, 'Sheet', '电化学储能', 'VariableNamingRule', 'preserve');
N_es = height(esData);
[~, area_es] = ismember(string(esData.AreaID), AreaID);
A_es = sparse(area_es, (1:N_es)', ones(N_es,1), Narea, N_es);
P_es_max = esData.CAP;
E_es_max = esData.ENERGY_W10KWH;
E_es_min = E_es_max.*esData.SOC_MIN;
E_es_upper = E_es_max.*esData.SOC_MAX;
eta_es_ch = esData.ETA_CHARGE;
eta_es_dis = esData.ETA_DISCHARGE;
loss_es = esData.SELF_DISCHARGE;
c_es_degrade = (P_es_max.*esData.POWER_COST+E_es_max.*esData.ENERGY_COST) ...
    .*esData.REPLACE_FACTOR./(2*E_es_max.*esData.MAX_CYCLES); % 元/万千瓦时吞吐量
c_es_FOM = fixedCostScale*esData.FOM_COST_PERIOD; % 本周期功率运维，元/万千瓦
c_es_energy_FOM = fixedCostScale*esData.FOM_ENERGY_PERIOD; % 本周期能量运维，元/万千瓦时

% -------------------- 1.17 径流式及库容式水电输入 --------------------
hydRorData = readtable(unitFile, 'Sheet', '径流式水电', 'VariableNamingRule', 'preserve');
hydResData = readtable(unitFile, 'Sheet', '库容式水电', 'VariableNamingRule', 'preserve');
N_hyd_ror = height(hydRorData);
N_hyd_res = height(hydResData);
[~, area_hyd_ror] = ismember(string(hydRorData.AreaID), AreaID);
[~, area_hyd_res] = ismember(string(hydResData.AreaID), AreaID);
A_hyd_ror = sparse(area_hyd_ror, (1:N_hyd_ror)', ones(N_hyd_ror,1), Narea, N_hyd_ror);
A_hyd_res = sparse(area_hyd_res, (1:N_hyd_res)', ones(N_hyd_res,1), Narea, N_hyd_res);
% 海南源表给出月出力。直接读取同一水文情景，并在输入段扩展为本次小时序列。
hydMonthData = readtable(systemFile, 'Sheet', '水电月参数', 'VariableNamingRule', 'preserve');
hydMonthData = hydMonthData(string(hydMonthData.Hydrology)==hydrologyScenario,:);
P_hyd_ror_min = zeros(N_hyd_ror,T);
P_hyd_ror_expected = zeros(N_hyd_ror,T);
P_hyd_res_min = zeros(N_hyd_res,T);
P_hyd_res_expected = zeros(N_hyd_res,T);
for i = 1:N_hyd_ror
    hydRows = hydMonthData(string(hydMonthData.UnitKey)==string(hydRorData.UnitKey(i)),:);
    [~, monthRows] = ismember(month(Time),hydRows.Month);
    P_hyd_ror_min(i,:) = hydRows.ForcedW10k(monthRows)';
    P_hyd_ror_expected(i,:) = hydRows.ExpectedW10k(monthRows)';
end
for i = 1:N_hyd_res
    hydRows = hydMonthData(string(hydMonthData.UnitKey)==string(hydResData.UnitKey(i)),:);
    [~, monthRows] = ismember(month(Time),hydRows.Month);
    P_hyd_res_min(i,:) = hydRows.ForcedW10k(monthRows)';
    P_hyd_res_expected(i,:) = hydRows.ExpectedW10k(monthRows)';
end
% 库容水电按输入RegulationPeriod划分日/月电量预算，部分周期按覆盖小时计算。
hydPeriodUnit=zeros(0,1);hydPeriodHours=cell(0,1);E_hyd_available=zeros(0,1);
for i=1:N_hyd_res
    hydRows=hydMonthData(string(hydMonthData.UnitKey)==string(hydResData.UnitKey(i)),:);
    periodKind=char(string(hydResData.RegulationPeriod(i)));
    assert(ismember(string(periodKind),["day","month"]),'水电调节周期仅支持day/month。');
    periodStart=dateshift(Time,'start',periodKind);periods=unique(periodStart,'stable');
    for j=1:numel(periods)
        h=find(periodStart==periods(j));[~,mi]=ismember(month(Time(h)),hydRows.Month);
        hydPeriodUnit(end+1,1)=i;hydPeriodHours{end+1,1}=h;
        E_hyd_available(end+1,1)=sum(hydRows.AverageW10k(mi))*Delta_t;
    end
end
N_hyd_period=numel(hydPeriodUnit);

% -------------------- 1.18 光热输入 --------------------
cspData = readtable(unitFile, 'Sheet', '光热', 'VariableNamingRule', 'preserve');
N_csp = height(cspData);
[~, area_csp] = ismember(string(cspData.AreaID), AreaID);
A_csp = sparse(area_csp, (1:N_csp)', ones(N_csp,1), Narea, N_csp);
P_csp_max = cspData.CAP;
eta_csp = cspData.THERMAL_EFFICIENCY;
u_csp_0 = cspData.INIT_STATUS;
P_csp_0 = cspData.INIT_POWER;
cspTimeData = readtable(systemFile, 'Sheet', '光热时序', 'VariableNamingRule', 'preserve');
if isnumeric(cspTimeData.Time)
    cspTimeData.Time = datetime(cspTimeData.Time, 'ConvertFrom', 'excel');
end
DNI = nan(N_csp,T);
for i = 1:N_csp
    solarRows = cspTimeData(string(cspTimeData.UnitKey)==string(cspData.UnitKey(i)),:);
    [~, timeRows] = ismember(Time, dateshift(solarRows.Time,'start','hour','nearest'));
    DNI(i,:) = solarRows.DNI_W_m2(timeRows)';
end
Q_csp_sf = repmat(cspData.SOLAR_MULTIPLE.*P_csp_max./ ...
    (eta_csp.*cspData.DNI_REFERENCE),1,T).*DNI; % 万千瓦t，DNI比值无量纲

% -------------------- 1.19 新能源友好电站输入 --------------------
friendlyData = readtable(unitFile, 'Sheet', '新能源友好电站', 'VariableNamingRule', 'preserve');
N_fr = height(friendlyData);
[~, area_fr] = ismember(string(friendlyData.AreaID), AreaID);
A_fr = sparse(area_fr, (1:N_fr)', ones(N_fr,1), Narea, N_fr);
P_fr_es_max = friendlyData.ES_POWER;
E_fr_max = friendlyData.ENERGY_W10KWH;
E_fr_min = E_fr_max.*friendlyData.SOC_MIN;
E_fr_upper = E_fr_max.*friendlyData.SOC_MAX;
friendlyTimeData = readtable(systemFile, 'Sheet', '友好电站时序', 'VariableNamingRule', 'preserve');
if isnumeric(friendlyTimeData.Time)
    friendlyTimeData.Time = datetime(friendlyTimeData.Time, 'ConvertFrom', 'excel');
end
P_fr_wind_available = nan(N_fr,T);
P_fr_pv_available = nan(N_fr,T);
for i = 1:N_fr
    frRows = friendlyTimeData(string(friendlyTimeData.UnitKey)==string(friendlyData.UnitKey(i)),:);
    [~, timeRows] = ismember(Time, dateshift(frRows.Time,'start','hour','nearest'));
    P_fr_wind_available(i,:) = frRows.WindAvailable_W10k(timeRows)';
    P_fr_pv_available(i,:) = frRows.PVAvailable_W10k(timeRows)';
end
c_fr_degrade = (P_fr_es_max.*friendlyData.POWER_COST+E_fr_max.*friendlyData.ENERGY_COST) ...
    .*friendlyData.REPLACE_FACTOR./(2*E_fr_max.*friendlyData.MAX_CYCLES);

% -------------------- 1.20 企业需求响应及失负荷输入 --------------------
% 需求响应.docx 2.6：邀约仅约束转出/削减；连续响应时长仅作资源属性，不增加二元变量。
loadParameterData = readtable(systemFile,'Sheet','分区负荷参数','VariableNamingRule','preserve');
[~,loadParameterRows]=ismember(AreaID,string(loadParameterData.AreaID));
loadParameterData=loadParameterData(loadParameterRows,:); % 仅继续读取失负荷允许比例
enterpriseFile=systemFile; % 企业需求响应统一放在算例系统参数.xlsx
drEnterpriseData=readtable(enterpriseFile,'Sheet','需求响应企业','VariableNamingRule','preserve');
drEnterpriseData=drEnterpriseData(drEnterpriseData.Enabled==1,:);
DR_ID=string(drEnterpriseData.EnterpriseID);N_dr=height(drEnterpriseData);
[~,drArea]=ismember(string(drEnterpriseData.AreaID),AreaID);
assert(all(drArea>0) && numel(unique(DR_ID))==N_dr,'需求响应企业分区或编号无效。');
assert(all(ismember(string(drEnterpriseData.DRType),["转移","削减"])),'企业类型仅允许转移或削减。');
A_dr=sparse(drArea,(1:N_dr)',1,Narea,N_dr);
drInviteData=readtable(enterpriseFile,'Sheet','需求响应邀约','VariableNamingRule','preserve');
drCapacityData=readtable(enterpriseFile,'Sheet','需求响应时序','VariableNamingRule','preserve');
drDailyData=readtable(enterpriseFile,'Sheet','需求响应日限额','VariableNamingRule','preserve');
if isnumeric(drInviteData.Time),drInviteData.Time=datetime(drInviteData.Time,'ConvertFrom','excel');end
if isnumeric(drCapacityData.Time),drCapacityData.Time=datetime(drCapacityData.Time,'ConvertFrom','excel');end
if isnumeric(drDailyData.Date),drDailyData.Date=datetime(drDailyData.Date,'ConvertFrom','excel');end
% Excel日期转换可能产生微秒偏差；仅校正1毫秒以内的整点误差。
% 真正的非整点数据仍报错，不把缺失时间补成可参与时段。
drInviteHour=dateshift(drInviteData.Time,'start','hour','nearest');
drCapacityHour=dateshift(drCapacityData.Time,'start','hour','nearest');
drBudgetDay=dateshift(drDailyData.Date,'start','day','nearest');
assert(all(abs(seconds(drInviteData.Time-drInviteHour))<=0.001),'企业邀约包含非整点或无效时间。');
assert(all(abs(seconds(drCapacityData.Time-drCapacityHour))<=0.001),'企业能力时序包含非整点或无效时间。');
assert(all(abs(seconds(drDailyData.Date-drBudgetDay))<=0.001),'企业日限额包含非零点或无效日期。');
drInviteData.Time=drInviteHour;
drCapacityData.Time=drCapacityHour;
drDailyData.Date=drBudgetDay;
assert(numel(unique(drInviteData.Time))==height(drInviteData),'企业邀约存在重复时间。');
[~,inviteRows]=ismember(Time,drInviteData.Time);
assert(all(inviteRows>0),'企业邀约时序未覆盖仿真周期。');
Day=unique(dateshift(Time,'start','day'),'stable');Nday=numel(Day);
DR_available=zeros(N_dr,T);
P_dr_out_max=zeros(N_dr,T);P_dr_in_max=zeros(N_dr,T);P_dr_cut_max=zeros(N_dr,T);
E_dr_cut_day_max=zeros(N_dr,Nday);
shiftFrom=cell(N_dr,1);shiftTo=cell(N_dr,1);
for i=1:N_dr
    DR_available(i,:)=drInviteData{inviteRows,char(DR_ID(i))}';
    assert(all(ismember(DR_available(i,:),[0,1])),'企业邀约只能是0或1。');
    rows=drCapacityData(string(drCapacityData.EnterpriseID)==DR_ID(i),:);
    [~,timeRows]=ismember(Time,rows.Time);
    dayRows=drDailyData(string(drDailyData.EnterpriseID)==DR_ID(i),:);
    [~,dayIndex]=ismember(Day,dayRows.Date);
    assert(all(timeRows>0) && all(dayIndex>0),'企业能力或日预算未覆盖仿真周期。');
    if string(drEnterpriseData.DRType(i))=="转移"
        P_dr_out_max(i,:)=min(rows.ShiftOutMax_W10k(timeRows)',drEnterpriseData.MaxPotential_W10k(i)).*DR_available(i,:);
        P_dr_in_max(i,:)=min(rows.ShiftInMax_W10k(timeRows)',drEnterpriseData.MaxPotential_W10k(i));
    else
        P_dr_cut_max(i,:)=min(rows.CutMax_W10k(timeRows)',drEnterpriseData.MaxPotential_W10k(i)).*DR_available(i,:);
        E_dr_cut_day_max(i,:)=dayRows.CutEnergyMax_W10kWh(dayIndex)';
    end
    % 仅生成同企业、同日、符合转移距离的有向边；不跨企业补回电量。
    fromByDay=cell(Nday,1);toByDay=cell(Nday,1);
    for d=1:Nday
        dayHours=find(dateshift(Time,'start','day')==Day(d));
        [origin,destination]=ndgrid(dayHours,dayHours);
        allowed=abs(origin-destination)>0 & abs(origin-destination)*Delta_t<=drEnterpriseData.ShiftWindow_h(i);
        allowed=allowed & reshape(P_dr_out_max(i,origin(:))>0,size(origin)) ...
            & reshape(P_dr_in_max(i,destination(:))>0,size(destination));
        fromByDay{d}=origin(allowed);toByDay{d}=destination(allowed);
    end
    shiftFrom{i}=vertcat(fromByDay{:});shiftTo{i}=vertcat(toByDay{:});
end

% -------------------- 1.21 省间互济物理通道 --------------------
N_inter = 0;
A_inter = sparse(Narea,0);
interForward = zeros(0,1);
interReverse = zeros(0,1);
interPrice = zeros(0,1);
if useInterprovincial
    interLineData = readtable(systemFile, 'Sheet', '省间通道', 'VariableNamingRule', 'preserve');
    interLineData = interLineData(interLineData.Enabled==1,:);
    N_inter = height(interLineData);
    [~, interFrom] = ismember(string(interLineData.FromArea), AreaID);
    [~, interTo] = ismember(string(interLineData.ToArea), AreaID);
    A_inter = sparse([interFrom;interTo],[(1:N_inter)';(1:N_inter)'], ...
        [-ones(N_inter,1);ones(N_inter,1)],Narea,N_inter);
    interForward = interLineData.ForwardW10k;
    interReverse = interLineData.ReverseW10k;
    interPrice = interLineData.PenaltyCost; % 元/万千瓦时，每条物理通道只计一次
end

% -------------------- 1.22 按省汇总每周负荷峰值 --------------------
weekStart = dateshift(Time,'start','day')-days(mod(weekday(Time)+5,7));
Week = unique(weekStart,'stable');
P_week_peak = zeros(Nprovince,T);
for p = 1:Nprovince
    provinceLoad = sum(P_load_all(areaProvince==p,:),1)'; % 与逐时平衡共用相同负荷数据
    for k = 1:numel(Week)
        sourceHours = loadTime>=Week(k) & loadTime<Week(k)+days(7);
        P_week_peak(p,weekStart==Week(k)) = max(provinceLoad(sourceHours));
    end
end

fprintf('输入已读取：%d个分区，%d小时。开始建立决策变量。\n', Narea, T);

% -------------------- 1.23 氢储能与压缩空气储能输入 --------------------
% 氢储能库存按kg建模，电功率按万千瓦；燃料电池kWh/kg须除以10000。
% 两类新储能暂不提供备用（收资未给备用能力），初始库存优化、首末库存相等。
h2Data=readtable(unitFile,'Sheet','氢储能','VariableNamingRule','preserve');
caesData=readtable(unitFile,'Sheet','压缩空气储能','VariableNamingRule','preserve');
N_h2=height(h2Data);N_caes=height(caesData);
[~,area_h2]=ismember(string(h2Data.AreaID),AreaID);
[~,area_caes]=ismember(string(caesData.AreaID),AreaID);
A_h2=sparse(area_h2,(1:N_h2)',ones(N_h2,1),Narea,N_h2);
A_caes=sparse(area_caes,(1:N_caes)',ones(N_caes,1),Narea,N_caes);
h2TimeData=readtable(systemFile,'Sheet','氢储能时序','VariableNamingRule','preserve');
if isnumeric(h2TimeData.Time),h2TimeData.Time=datetime(h2TimeData.Time,'ConvertFrom','excel');end
h2Available=zeros(N_h2,T);
for i=1:N_h2
    q=h2TimeData(string(h2TimeData.UnitKey)==string(h2Data.UnitKey(i)),:);
    [ok,ix]=ismember(Time,dateshift(q.Time,'start','hour','nearest'));
    assert(all(ok),'氢储能可用时序未覆盖仿真周期。');
    h2Available(i,:)=q.Available(ix)';
end

%% 二、决策变量
% 各储能E_*(:,1)即优化初始能量，不再读取初始SOC/热量；所有边界受上下限约束。
% 期末等于期初，防止净消耗初始库存；滚动窗口沿用同一条能量轨迹。
% -------------------- 2.1 煤电 --------------------
yalmip('clear');
P_th = sdpvar(N_th, T, 'full');             % 机组实际出力，万千瓦
u_th = binvar(N_th, T, 'full');             % 运行状态
% 启停由u差分确定；v/w取[0,1]连续时，零碎值只会收紧最小启停和出力约束、增加启停成本，
% 启停成本非负即可取v=max(Δu,0)，可行域与最优值不变，只在u上分支。
% 若输入出现负启停成本，自动恢复0/1变量。
if any(costScale*[thData.COST_START_UP;thData.COST_SHUT_DOWN]<0)
    v_th = binvar(N_th, T, 'full'); w_th = binvar(N_th, T, 'full');
else
    v_th = sdpvar(N_th, T, 'full');         % 启动状态
    w_th = sdpvar(N_th, T, 'full');         % 停机状态
end
% 连续累计量由启停变量递推确定，不新增整数决策；用于紧凑最小开停机约束。
V_th_count = sdpvar(N_th, T+1, 'full'); % 时段边界累计启动次数
W_th_count = sdpvar(N_th, T+1, 'full'); % 时段边界累计停机次数
m_th = sdpvar(N_th,T,'full');             % 检修状态，由开始变量及工期确定为0/1
v_th_mt = binvar(N_th,T,'full');           % 检修开始状态，1表示本小时开始检修
MT_th_count = sdpvar(N_th,T+1,'full');     % 累计检修开始次数，稀疏表达连续工期
R_th_hot = sdpvar(N_th, T, 'full'); % 热备用，万千瓦
R_th_cold = sdpvar(N_th, T, 'full'); % 冷备用，万千瓦
F_th = sdpvar(N_th, T, 'full');             % 燃料成本速率，元/h
CO2_th = sdpvar(N_th, T, 'full');           % 排放速率，t/h
% 五段分段线性采用增量式：delta为各段已用功率，z(k)=1表示第k段已用满。
% 与原“节点权重+段选择”描述同一条折线，每台机组每小时少1个整数变量，松弛更紧。
delta_th = cell(N_th, 1);                  % 每台机组5段增量功率，万千瓦
z_th = cell(N_th, 1);                      % 每台机组前4段是否用满
for i = 1:N_th
    delta_th{i} = sdpvar(5, T, 'full');
    z_th{i} = binvar(4, T, 'full');
end

% -------------------- 2.2 气电 --------------------
P_gas = sdpvar(N_gas, T, 'full');           % 实际出力，万千瓦
u_gas = binvar(N_gas, T, 'full');           % 运行状态
if any(costScale*[gasData.COST_START_UP;gasData.COST_SHUT_DOWN]<0) % 规则同煤电
    v_gas = binvar(N_gas, T, 'full'); w_gas = binvar(N_gas, T, 'full');
else
    v_gas = sdpvar(N_gas, T, 'full');       % 启动状态
    w_gas = sdpvar(N_gas, T, 'full');       % 停机状态
end
% 连续累计量由启停变量递推确定，不新增整数决策；用于紧凑最小开停机约束。
V_gas_count = sdpvar(N_gas, T+1, 'full'); % 时段边界累计启动次数
W_gas_count = sdpvar(N_gas, T+1, 'full'); % 时段边界累计停机次数
R_gas_hot = sdpvar(N_gas, T, 'full'); % 热备用，万千瓦
R_gas_cold = sdpvar(N_gas, T, 'full'); % 冷备用，万千瓦

% -------------------- 2.3 生物质 --------------------
P_bio = sdpvar(N_bio,T,'full');            % 生物质实际出力，万千瓦
u_bio = binvar(N_bio,T,'full');           % 运行状态，1开机、0停机
v_bio = sdpvar(N_bio,T,'full');           % 启动状态；由相邻开机状态精确确定0/1
w_bio = sdpvar(N_bio,T,'full');           % 停机状态；即使启停费用为0也不允许虚假启停
V_bio_count = sdpvar(N_bio,T+1,'full');    % 累计启动次数，适配滚动求解
W_bio_count = sdpvar(N_bio,T+1,'full');    % 累计停机次数

% -------------------- 2.4 径流式及库容式水电 --------------------
P_hyd_ror = sdpvar(N_hyd_ror,T,'full');
P_hyd_res = sdpvar(N_hyd_res,T,'full');
R_hyd_hot = sdpvar(N_hyd_res,T,'full');
E_hyd_curt = sdpvar(N_hyd_period,1,'full'); % 调节周期弃水电量，万千瓦时

% -------------------- 2.5 电化学储能 --------------------
P_es_charge = sdpvar(N_es,T,'full');        % 单机充电功率，万千瓦
P_es_discharge = sdpvar(N_es,T,'full');     % 单机放电功率，万千瓦
u_es_ch = binvar(N_es,T,'full');
u_es_dis = 1-u_es_ch;                      % 充放互斥只需一个整数：非充电即允许放电
E_es = sdpvar(N_es,T+1,'full');
R_es_hot = sdpvar(N_es,T,'full');

% -------------------- 2.6 抽水蓄能 --------------------
P_ps_gen = sdpvar(N_ps, T, 'full');         % 发电功率，万千瓦
P_ps_pump = sdpvar(N_ps, T, 'full');        % 抽水吸收功率，万千瓦
u_ps_gen = binvar(N_ps, T, 'full');         % 单机发电状态
u_ps_pump = binvar(N_ps, T, 'full');        % 单机抽水状态
u_ps_area_gen = binvar(Narea, T, 'full');   % 分区发电方向
u_ps_area_pump = binvar(Narea, T, 'full');  % 分区抽水方向
R_ps_hot = sdpvar(N_ps, T, 'full');         % 抽蓄热备用，万千瓦
E_ps = sdpvar(N_ps, T+1, 'full');           % 第1列为初始能量，后续列为时段末能量

% -------------------- 2.7 风电 --------------------
P_wind_on = sdpvar(Narea,T,'full');        % 分区陆风实际出力，万千瓦
P_wind_off = sdpvar(Narea,T,'full');       % 分区海风实际出力，万千瓦
P_wind_on_curt = sdpvar(Narea,T,'full');   % 分区陆风弃电，万千瓦
P_wind_off_curt = sdpvar(Narea,T,'full');  % 分区海风弃电，万千瓦
P_wind = P_wind_on+P_wind_off;            % 总风电表达式，仅汇总不重复建变量
P_wind_curt = P_wind_on_curt+P_wind_off_curt;

% -------------------- 2.8 光伏 --------------------
P_pv = sdpvar(Narea, T, 'full');            % 分区光伏实际出力，万千瓦
P_pv_curt = sdpvar(Narea, T, 'full');       % 分区弃光功率，万千瓦

% -------------------- 2.9 新能源友好电站 --------------------
P_fr_wind_out = sdpvar(N_fr,T,'full');
P_fr_wind_ch = sdpvar(N_fr,T,'full');
P_fr_wind_curt = sdpvar(N_fr,T,'full');
P_fr_pv_out = sdpvar(N_fr,T,'full');
P_fr_pv_ch = sdpvar(N_fr,T,'full');
P_fr_pv_curt = sdpvar(N_fr,T,'full');
P_fr_charge = sdpvar(N_fr,T,'full');
P_fr_discharge = sdpvar(N_fr,T,'full');
u_fr_ch = binvar(N_fr,T,'full');
u_fr_dis = 1-u_fr_ch;                      % 同电化学储能，一个整数表示充放互斥
E_fr = sdpvar(N_fr,T+1,'full');

% -------------------- 2.10 核电 --------------------
P_nuc = sdpvar(N_nuc, T, 'full');           % 核电实际出力，万千瓦；不优化经济启停

% -------------------- 2.11 光热 --------------------
P_csp_unit = sdpvar(N_csp,T,'full');        % 发电功率，万千瓦e
u_csp = binvar(N_csp,T,'full');
v_csp = binvar(N_csp,T,'full');
w_csp = binvar(N_csp,T,'full');
Q_csp_in = sdpvar(N_csp,T,'full');          % 充热，万千瓦t
Q_csp_out = sdpvar(N_csp,T,'full');         % 放热，万千瓦t
Q_csp_curt = sdpvar(N_csp,T,'full');        % 弃热，万千瓦t
Q_csp_pg = sdpvar(N_csp,T,'full');          % 汽轮机吸热，万千瓦t
u_csp_in = binvar(N_csp,T,'full');
u_csp_out = 1-u_csp_in;                    % 充放热互斥，一个整数即可
E_csp = sdpvar(N_csp,T+1,'full');           % 储热量，万千瓦时t

% -------------------- 2.12 负荷与省内交换 --------------------
P_shed = sdpvar(Narea, T, 'full');          % 失负荷，万千瓦；不是需求响应P_cut
P_line = sdpvar(N_line, T, 'full');     % 双向通道功率，万千瓦，可正可负

% -------------------- 2.13 需求响应与省间互济 --------------------
% 企业级连续决策；先逐企业优化，再通过A_dr汇总到原分区功率平衡。
P_shift_out_enterprise=sdpvar(N_dr,T,'full');
P_shift_in_enterprise=sdpvar(N_dr,T,'full');
P_cut_enterprise=sdpvar(N_dr,T,'full');
P_shift_out=A_dr*P_shift_out_enterprise;
P_shift_in=A_dr*P_shift_in_enterprise;
P_cut=A_dr*P_cut_enterprise;
P_shift_pair=cell(N_dr,1);
for i=1:N_dr,P_shift_pair{i}=sdpvar(numel(shiftFrom{i}),1,'full');end
F_inter = sdpvar(N_inter,T,'full');
F_inter_abs = sdpvar(N_inter,T,'full');

fprintf('开始建立设备约束、备用及功率平衡。\n');

% -------------------- 2.15 氢储能与压缩空气储能 --------------------
P_h2_charge=sdpvar(N_h2,T,'full');          % 电解槽耗电，万千瓦
P_h2_discharge=sdpvar(N_h2,T,'full');       % 燃料电池发电，万千瓦
H_h2=sdpvar(N_h2,T+1,'full');              % 时段边界储氢量，kg
R_h2_hot=sdpvar(N_h2,T,'full');            % 氢储能热备用，万千瓦
u_h2_ch=binvar(N_h2,T,'full');             % 1制氢、0允许发电/待机
P_caes_charge=sdpvar(N_caes,T,'full');      % 压缩机耗电，万千瓦
P_caes_discharge=sdpvar(N_caes,T,'full');   % 膨胀发电功率，万千瓦
E_caes=sdpvar(N_caes,T+1,'full');          % 等效储能，万千瓦时
R_caes_hot=sdpvar(N_caes,T,'full');        % 压缩空气储能热备用，万千瓦
u_caes_ch=binvar(N_caes,T,'full');

%% 三、约束条件
Constraints = [];

% -------------------- 3.1 煤电约束 --------------------
% PDF 2.1.1：燃煤产汽驱动汽轮机；含启停、检修、出力、爬坡、备用与分段成本/排放。
% 本周期开始事件与上周期尚未完成的检修叠加，允许末端仍处于检修。
Constraints=[Constraints,0<=m_th,m_th<=1,MT_th_count(:,1)==0];
Constraints=[Constraints,MT_th_count(:,2:T+1)-MT_th_count(:,1:T)==v_th_mt];
Constraints=[Constraints,v_th_mt<=double(coalAllowedStart)];
for i=1:N_th
    L=L_th_maintenance(i);
    if L==0 || coalStartedBefore(i)
        Constraints=[Constraints,v_th_mt(i,:)==0,m_th(i,:)==double(coalCarryMask(i,:))];
    else
        Constraints=[Constraints,MT_th_count(i,T+1)<=1];
        if coalMustStart(i),Constraints=[Constraints,MT_th_count(i,T+1)==1];end
        firstBoundary=max(1,(1:T)-L+1);
        Constraints=[Constraints,m_th(i,:)==MT_th_count(i,2:T+1)-MT_th_count(i,firstBoundary)];
    end
end
% 供暖机组在供暖期必须开机且不得检修；普通机组及非供暖期正常优化。
Constraints=[Constraints,u_th>=double(HeatingMustRun_th),m_th<=1-double(HeatingMustRun_th)];

u_th_previous = [u_th_0, u_th(:,1:T-1)];
Constraints = [Constraints, u_th-u_th_previous == v_th-w_th];
Constraints = [Constraints, v_th>=0, w_th>=0, v_th+w_th <= 1, u_th <= 1-m_th];
Constraints = [Constraints, P_th_min.*u_th <= P_th];
% 热备用与实际出力共用在线容量；冷备用限于未检修的停机容量。
Constraints = [Constraints, P_th+R_th_hot <= repmat(P_th_max,1,T).*u_th];
Constraints = [Constraints, R_th_hot>=0, R_th_cold>=0];
Constraints = [Constraints, R_th_cold<=repmat(P_th_max,1,T).*(1-u_th)];
Constraints = [Constraints, R_th_cold<=repmat(P_th_max,1,T).*(1-m_th)];
P_th_previous = [P_th_0, P_th(:,1:T-1)];
Constraints = [Constraints, P_th-P_th_previous <= ...
    repmat(RU_th,1,T).*u_th_previous + repmat(SU_th,1,T).*(u_th-u_th_previous)];
Constraints = [Constraints, P_th_previous-P_th <= ...
    repmat(RD_th,1,T).*u_th + repmat(SD_th,1,T).*(u_th_previous-u_th)];
% 启停时段出力有效不等式：启动当时出力≤SU，下一时段停机则本时段出力≤SD。
% 由上方爬坡及上限约束推出，不改变可行域，只收紧线性松弛、加快下界提升。
% 最小开机≥2h时同一时段不会既刚启动又将停机；首时段初态功率另有取值，不加启动项。
tightUnit_th = T_th_up>=2;
if any(tightUnit_th) && T>1
    startCoef_th = repmat(max(P_th_max-SU_th,0),1,T-1); startCoef_th(:,1) = 0;
    Constraints = [Constraints, P_th(tightUnit_th,1:T-1) <= ...
        repmat(P_th_max(tightUnit_th),1,T-1).*u_th(tightUnit_th,1:T-1) - ...
        startCoef_th(tightUnit_th,:).*v_th(tightUnit_th,1:T-1) - ...
        repmat(max(P_th_max(tightUnit_th)-SD_th(tightUnit_th),0),1,T-1).*w_th(tightUnit_th,2:T)];
end

% 最小开停机约束：周期起点承接初始持续时间，尾端按PDF截断到T。
Constraints = [Constraints, V_th_count(:,1)==0, W_th_count(:,1)==0];
Constraints = [Constraints, V_th_count(:,2:T+1)-V_th_count(:,1:T)==v_th];
Constraints = [Constraints, W_th_count(:,2:T+1)-W_th_count(:,1:T)==w_th];
for i = 1:N_th
    remaining = max(0, u_th_0(i)*T_th_up(i) + (1-u_th_0(i))*T_th_down(i)-T_th_initial(i));
    if remaining > 0
        Constraints = [Constraints, u_th(i,1:min(T,remaining)) == u_th_0(i)];
    end
    % 最近U小时启动次数≤当前开机状态；最近D小时停机次数≤当前停机状态。
    % 与逐次启停后的保持状态要求等价；尾端自然截断，初始剩余义务仍由上方约束承接。
    % 累计量差仅含两个非零系数，避免逐滞后展开或稠密三角累计矩阵。
    if T_th_up(i)>0
        firstBoundary = max(1,(1:T)-T_th_up(i)+1);
        Constraints = [Constraints, V_th_count(i,2:T+1)-V_th_count(i,firstBoundary)<=u_th(i,:)];
    end
    if T_th_down(i)>0
        firstBoundary = max(1,(1:T)-T_th_down(i)+1);
        Constraints = [Constraints, W_th_count(i,2:T+1)-W_th_count(i,firstBoundary)<=1-u_th(i,:)];
    end
end
% 五段分段线性模型（增量式）：停机时各段为0；运行时从第一节点起依次填段，
% 前段用满(z=1)后才允许使用下一段，取值仍严格落在原六节点折线上。
% 燃料与CO2均为凹/凸混合折线，必须保留整数；增量式的线性松弛即折线凸包，比原段选择式紧。
% 按每台机组一次性建立全部时段，避免逐小时创建大量独立对象。
for i = 1:N_th
    dP_node = max(diff(P_th_node(i,:))',0);                  % 各段功率宽度
    slope_F = diff(F_th_node(i,:))'./dP_node;                % 各段燃料成本斜率
    slope_CO2 = diff(CO2_th_node(i,:))'./dP_node;            % 各段排放斜率
    slope_F(dP_node<=0) = 0; slope_CO2(dP_node<=0) = 0;       % 上下限重合（或下限高于上限）时段宽为0
    Constraints = [Constraints, delta_th{i} >= 0];
    Constraints = [Constraints, delta_th{i}(1,:) <= dP_node(1)*u_th(i,:)];
    Constraints = [Constraints, delta_th{i}(1:4,:) >= repmat(dP_node(1:4),1,T).*z_th{i}];
    Constraints = [Constraints, delta_th{i}(2:5,:) <= repmat(dP_node(2:5),1,T).*z_th{i}];
    Constraints = [Constraints, P_th(i,:) == P_th_node(i,1)*u_th(i,:) + sum(delta_th{i},1)];
    Constraints = [Constraints, F_th(i,:) == F_th_node(i,1)*u_th(i,:) + slope_F'*delta_th{i}];
    Constraints = [Constraints, CO2_th(i,:) == CO2_th_node(i,1)*u_th(i,:) + slope_CO2'*delta_th{i}];
end

% -------------------- 3.2 气电约束 --------------------
% PDF 2.1.2：燃气驱动燃气轮机；含启停、检修、出力、爬坡、备用约束。
% 供暖气电在供暖期强制开机；固定检修与供暖冲突时需先调整检修输入。
assert(~any(m_gas(HeatingMustRun_gas)>0),'供暖气电固定检修与供暖期冲突，请调整检修计划。');
Constraints=[Constraints,u_gas>=double(HeatingMustRun_gas)];
u_gas_previous = [u_gas_0, u_gas(:,1:T-1)];
Constraints = [Constraints, u_gas-u_gas_previous == v_gas-w_gas];
Constraints = [Constraints, v_gas>=0, w_gas>=0, v_gas+w_gas <= 1, u_gas <= 1-m_gas];
Constraints = [Constraints, P_gas_min.*u_gas <= P_gas];
% 热备用与实际出力共用在线容量；冷备用限于未检修的停机容量。
Constraints = [Constraints, P_gas+R_gas_hot <= repmat(P_gas_max,1,T).*u_gas];
Constraints = [Constraints, R_gas_hot>=0, R_gas_cold>=0];
Constraints = [Constraints, R_gas_cold<=repmat(P_gas_max,1,T).*(1-u_gas)];
Constraints = [Constraints, R_gas_cold<=repmat(P_gas_max,1,T).*(1-m_gas)];
P_gas_previous = [P_gas_0, P_gas(:,1:T-1)];
Constraints = [Constraints, P_gas-P_gas_previous <= ...
    repmat(RU_gas,1,T).*u_gas_previous + repmat(SU_gas,1,T).*(u_gas-u_gas_previous)];
Constraints = [Constraints, P_gas_previous-P_gas <= ...
    repmat(RD_gas,1,T).*u_gas + repmat(SD_gas,1,T).*(u_gas_previous-u_gas)];
% 启停时段出力有效不等式，推导及适用条件同煤电。
tightUnit_gas = T_gas_up>=2;
if any(tightUnit_gas) && T>1
    startCoef_gas = repmat(max(P_gas_max-SU_gas,0),1,T-1); startCoef_gas(:,1) = 0;
    Constraints = [Constraints, P_gas(tightUnit_gas,1:T-1) <= ...
        repmat(P_gas_max(tightUnit_gas),1,T-1).*u_gas(tightUnit_gas,1:T-1) - ...
        startCoef_gas(tightUnit_gas,:).*v_gas(tightUnit_gas,1:T-1) - ...
        repmat(max(P_gas_max(tightUnit_gas)-SD_gas(tightUnit_gas),0),1,T-1).*w_gas(tightUnit_gas,2:T)];
end

% 最小开停机约束：周期起点承接初始持续时间，尾端按PDF截断到T。
Constraints = [Constraints, V_gas_count(:,1)==0, W_gas_count(:,1)==0];
Constraints = [Constraints, V_gas_count(:,2:T+1)-V_gas_count(:,1:T)==v_gas];
Constraints = [Constraints, W_gas_count(:,2:T+1)-W_gas_count(:,1:T)==w_gas];
for i = 1:N_gas
    remaining = max(0, u_gas_0(i)*T_gas_up(i) + (1-u_gas_0(i))*T_gas_down(i)-T_gas_initial(i));
    if remaining > 0
        Constraints = [Constraints, u_gas(i,1:min(T,remaining)) == u_gas_0(i)];
    end
    % 最近U小时启动次数≤当前开机状态；最近D小时停机次数≤当前停机状态。
    % 与逐次启停后的保持状态要求等价；尾端自然截断，初始剩余义务仍由上方约束承接。
    % 累计量差仅含两个非零系数，避免逐滞后展开或稠密三角累计矩阵。
    if T_gas_up(i)>0
        firstBoundary = max(1,(1:T)-T_gas_up(i)+1);
        Constraints = [Constraints, V_gas_count(i,2:T+1)-V_gas_count(i,firstBoundary)<=u_gas(i,:)];
    end
    if T_gas_down(i)>0
        firstBoundary = max(1,(1:T)-T_gas_down(i)+1);
        Constraints = [Constraints, W_gas_count(i,2:T+1)-W_gas_count(i,firstBoundary)<=1-u_gas(i,:)];
    end
end

% -------------------- 3.3 生物质约束 --------------------
% 生物质参照气电进行启停优化，保留两期出力、固定检修和电量预算，不设爬坡。
u_bio_previous=[u_bio_0,u_bio(:,1:T-1)];
Constraints=[Constraints,u_bio-u_bio_previous==v_bio-w_bio];
Constraints=[Constraints,v_bio>=0,w_bio>=0,v_bio+w_bio<=1];
% 以下上限与运行状态结合，精确识别启动和停机，无需新增两组二元变量。
Constraints=[Constraints,v_bio<=u_bio,v_bio<=1-u_bio_previous];
Constraints=[Constraints,w_bio<=u_bio_previous,w_bio<=1-u_bio];
assert(~any(m_bio(HeatingMustRun_bio)>0),'供暖生物质固定检修与供暖期冲突，请调整检修计划。');
Constraints=[Constraints,u_bio<=1-m_bio,u_bio>=double(HeatingMustRun_bio)];
Constraints=[Constraints,P_bio_min.*u_bio<=P_bio,P_bio<=repmat(P_bio_max,1,T).*u_bio];
Constraints=[Constraints,V_bio_count(:,1)==0,W_bio_count(:,1)==0];
Constraints=[Constraints,V_bio_count(:,2:T+1)-V_bio_count(:,1:T)==v_bio];
Constraints=[Constraints,W_bio_count(:,2:T+1)-W_bio_count(:,1:T)==w_bio];
for i=1:N_bio
    remaining=max(0,u_bio_0(i)*T_bio_up(i)+(1-u_bio_0(i))*T_bio_down(i)-T_bio_initial(i));
    if remaining>0,Constraints=[Constraints,u_bio(i,1:min(T,ceil(remaining)))==u_bio_0(i)];end
    firstBoundary=max(1,(1:T)-T_bio_up(i)+1);
    Constraints=[Constraints,V_bio_count(i,2:T+1)-V_bio_count(i,firstBoundary)<=u_bio(i,:)];
    firstBoundary=max(1,(1:T)-T_bio_down(i)+1);
    Constraints=[Constraints,W_bio_count(i,2:T+1)-W_bio_count(i,firstBoundary)<=1-u_bio(i,:)];
end

% 年度/本次周期可用燃料对应的累计发电量上限。
Constraints = [Constraints, sum(P_bio,2)*Delta_t<=E_bio_limit];

% -------------------- 3.4 水电约束（PDF 2.1.4、2.1.5） --------------------
% 径流式出力介于强迫与预想间；库容式另含周期可用电量与旋转备用。
if N_hyd_ror>0
    Constraints = [Constraints, P_hyd_ror_min<=P_hyd_ror, P_hyd_ror<=P_hyd_ror_expected];
end
if N_hyd_res>0
    Constraints = [Constraints, P_hyd_res_min<=P_hyd_res];
    Constraints = [Constraints, R_hyd_hot>=0, P_hyd_res+R_hyd_hot<=P_hyd_res_expected];
    for k = 1:N_hyd_period
        i = hydPeriodUnit(k);
        periods = hydPeriodHours{k};
        % 备用预留电量也占用周期可用电量，按PDF原式计入。
        E_hyd_used = sum(P_hyd_res(i,periods)+R_hyd_hot(i,periods))*Delta_t;
        Constraints = [Constraints, E_hyd_used<=E_hyd_available(k)];
        Constraints = [Constraints, E_hyd_curt(k)==E_hyd_available(k)-E_hyd_used, E_hyd_curt(k)>=0];
    end
end
Constraints=[Constraints,R_hyd_hot<=repmat(hydResData.CAP.*hydResData.CanHotReserve,1,T)];
P_hyd = A_hyd_ror*P_hyd_ror+A_hyd_res*P_hyd_res;

% -------------------- 3.5 电化学储能约束（PDF 2.2.1） --------------------
% 电池充放互斥、SOC时序递推与上下限、首末相等及旋转备用。
if N_es>0
    Constraints = [Constraints, 0<=P_es_charge, P_es_charge<=repmat(P_es_max,1,T).*u_es_ch];
    Constraints = [Constraints, 0<=P_es_discharge, P_es_discharge<=repmat(P_es_max,1,T).*u_es_dis];
    Constraints = [Constraints, E_es(:,2:T+1)==repmat(1-loss_es,1,T).*E_es(:,1:T) + ...
        repmat(eta_es_ch,1,T).*P_es_charge*Delta_t - repmat(1./eta_es_dis,1,T).*P_es_discharge*Delta_t];
    Constraints = [Constraints, repmat(E_es_min,T+1,1)<=E_es(:), E_es(:)<=repmat(E_es_upper,T+1,1)];
    Constraints = [Constraints, E_es(:,T+1)==E_es(:,1)];
    Constraints = [Constraints, R_es_hot>=0];
    Constraints = [Constraints, P_es_discharge+R_es_hot<=repmat(P_es_max,1,T).*(1-u_es_ch)];
    Constraints = [Constraints, repmat(reserveDuration(areaProvince(area_es)),1,T).*R_es_hot <= ...
        repmat(eta_es_dis,1,T).*(E_es(:,2:T+1)-repmat(E_es_min,1,T))];
end
P_es_dis = A_es*P_es_discharge;
P_es_ch = A_es*P_es_charge;

% -------------------- 氢储能约束 --------------------
% 制氢与发电互斥；库存衰减、转换效率及完整周期库存守恒。
if N_h2>0
    Constraints=[Constraints,0<=P_h2_charge,0<=P_h2_discharge];
    Constraints=[Constraints,repmat(h2Data.EL_POWER.*h2Data.EL_MIN_RATIO,1,T).*u_h2_ch<=P_h2_charge];
    Constraints=[Constraints,P_h2_charge<=repmat(h2Data.EL_POWER,1,T).*u_h2_ch, u_h2_ch<=h2Available];
    Constraints=[Constraints,P_h2_discharge<=repmat(h2Data.FC_POWER,1,T).*(h2Available-u_h2_ch)];
    % 可用且不制氢时，发电与热备用共用燃料电池功率；按时段末剩余氢量校核持续供电。
    % kg×kWh/kg÷10000转换为万千瓦时；备用仅预留，不重复计入实际耗氢。
    Constraints=[Constraints,R_h2_hot>=0];
    Constraints=[Constraints,P_h2_discharge+R_h2_hot<=repmat(h2Data.FC_POWER,1,T).*(h2Available-u_h2_ch)];
    Constraints=[Constraints,repmat(reserveDuration(areaProvince(area_h2)),1,T).*R_h2_hot <= ...
        repmat(h2Data.FC_KWH_PER_KG/1e4,1,T).*(H_h2(:,2:T+1)-repmat(h2Data.TANK_KG.*h2Data.SOC_MIN,1,T))];
    Constraints=[Constraints,H_h2(:,2:end)==repmat(1-h2Data.SELF_DISCHARGE,1,T).*H_h2(:,1:T) + ...
        repmat(h2Data.EL_KG_PER_W10KWH,1,T).*P_h2_charge*Delta_t - ...
        repmat(1e4./h2Data.FC_KWH_PER_KG,1,T).*P_h2_discharge*Delta_t];
    Constraints=[Constraints,repmat(h2Data.TANK_KG.*h2Data.SOC_MIN,T+1,1)<=H_h2(:), ...
        H_h2(:)<=repmat(h2Data.TANK_KG.*h2Data.SOC_MAX,T+1,1),H_h2(:,end)==H_h2(:,1)];
end
% -------------------- 压缩空气储能约束 --------------------
% 收资无补燃时为纯储能；若输入补燃费用，已合并入单位放电成本。
if N_caes>0
    Constraints=[Constraints,0<=P_caes_charge,P_caes_charge<=repmat(caesData.CAP,1,T).*u_caes_ch];
    Constraints=[Constraints,0<=P_caes_discharge,P_caes_discharge<=repmat(caesData.CAP,1,T).*(1-u_caes_ch)];
    % 非压缩充能时可提供热备用，同时校核膨胀发电余量和时段末可用储能。
    Constraints=[Constraints,R_caes_hot>=0];
    Constraints=[Constraints,P_caes_discharge+R_caes_hot<=repmat(caesData.CAP,1,T).*(1-u_caes_ch)];
    Constraints=[Constraints,repmat(reserveDuration(areaProvince(area_caes)),1,T).*R_caes_hot <= ...
        repmat(caesData.ETA_DISCHARGE,1,T).*(E_caes(:,2:T+1)-repmat(caesData.ENERGY_W10KWH.*caesData.SOC_MIN,1,T))];
    Constraints=[Constraints,E_caes(:,2:end)==repmat(1-caesData.SELF_DISCHARGE,1,T).*E_caes(:,1:T) + ...
        repmat(caesData.ETA_CHARGE,1,T).*P_caes_charge*Delta_t - ...
        repmat(1./caesData.ETA_DISCHARGE,1,T).*P_caes_discharge*Delta_t];
    Constraints=[Constraints,repmat(caesData.ENERGY_W10KWH.*caesData.SOC_MIN,T+1,1)<=E_caes(:), ...
        E_caes(:)<=repmat(caesData.ENERGY_W10KWH.*caesData.SOC_MAX,T+1,1),E_caes(:,end)==E_caes(:,1)];
end

% -------------------- 3.6 抽水蓄能约束 --------------------
% PDF 2.2.2：抽发互斥、分区方向一致、能量守恒及旋转备用。
Constraints = [Constraints, 0 <= P_ps_gen, P_ps_gen <= repmat(P_ps_max,1,T).*u_ps_gen];
Constraints = [Constraints, repmat(P_ps_pump_min,1,T).*u_ps_pump <= P_ps_pump];
Constraints = [Constraints, P_ps_pump <= repmat(P_ps_pump_max,1,T).*u_ps_pump];
Constraints = [Constraints, u_ps_gen+u_ps_pump <= 1];
Constraints = [Constraints, u_ps_gen <= 1-m_ps, u_ps_pump <= 1-m_ps];
% 同一分区内各机组的抽发方向一致，不能一部分抽水、另一部分发电。
% 分区仅一台抽蓄时，单机互斥已保证方向一致，不再建立冗余的分区方向整数。
psMultiArea = accumarray(area_ps,1,[Narea 1])>=2;
psMultiUnit = psMultiArea(area_ps);
if any(psMultiArea)
    Constraints = [Constraints, u_ps_area_gen(psMultiArea,:)+u_ps_area_pump(psMultiArea,:) <= 1];
    Constraints = [Constraints, u_ps_gen(psMultiUnit,:) <= u_ps_area_gen(area_ps(psMultiUnit),:)];
    Constraints = [Constraints, u_ps_pump(psMultiUnit,:) <= u_ps_area_pump(area_ps(psMultiUnit),:)];
end
% 时序能量守恒：抽水增加水库能量，发电消耗水库能量。
Constraints = [Constraints, E_ps(:,2:T+1) == E_ps(:,1:T) + ...
    repmat(eta_ps_pump,1,T).*P_ps_pump*Delta_t - ...
    repmat(1./eta_ps_gen,1,T).*P_ps_gen*Delta_t];
% 按列展开为逐元素界限，避免台数恰好等于T+1时被解释为矩阵不等式。
Constraints = [Constraints, repmat(E_ps_max.*SOC_ps_min,T+1,1) <= E_ps(:)];
Constraints = [Constraints, E_ps(:) <= repmat(E_ps_max.*SOC_ps_max,T+1,1)];
Constraints = [Constraints, E_ps(:,T+1)==E_ps(:,1)];

% 热备用同时受发电状态、功率余量和时段末储水能量限制。
Constraints = [Constraints, R_ps_hot>=0];
Constraints = [Constraints, P_ps_gen+R_ps_hot<=repmat(P_ps_max,1,T).*u_ps_gen];
Constraints = [Constraints, repmat(reserveDuration(areaProvince(area_ps)),1,T).*R_ps_hot <= ...
    repmat(eta_ps_gen,1,T).*(E_ps(:,2:T+1)-repmat(E_ps_max.*SOC_ps_min,1,T))];

% -------------------- 3.7 风电约束 --------------------
% PDF 2.3.1：风能经风轮发电；可用功率=实际出力+弃风。
Constraints = [Constraints, P_wind_on(:)>=0, P_wind_on_curt(:)>=0];
Constraints = [Constraints, P_wind_off(:)>=0, P_wind_off_curt(:)>=0];
Constraints = [Constraints, P_wind_on+P_wind_on_curt==P_wind_on_available];
Constraints = [Constraints, P_wind_off+P_wind_off_curt==P_wind_off_available];

% -------------------- 3.8 光伏约束 --------------------
% PDF 2.3.2：光伏电池经逆变发电；可用功率=实际出力+弃光。
Constraints = [Constraints, P_pv(:) >= 0, P_pv_curt(:) >= 0];
Constraints = [Constraints, P_pv+P_pv_curt == P_pv_available];

% -------------------- 3.9 新能源友好电站约束（PDF 2.3.3） --------------------
% 风光分直送、站内充电、弃电三部分；储能仅由站内风光充电。
if N_fr>0
    Constraints = [Constraints, P_fr_wind_out>=0, P_fr_wind_ch>=0, P_fr_wind_curt>=0];
    Constraints = [Constraints, P_fr_pv_out>=0, P_fr_pv_ch>=0, P_fr_pv_curt>=0];
    Constraints = [Constraints, P_fr_wind_out+P_fr_wind_ch+P_fr_wind_curt==P_fr_wind_available];
    Constraints = [Constraints, P_fr_pv_out+P_fr_pv_ch+P_fr_pv_curt==P_fr_pv_available];
    % 储能仅由本站风光充电，不额外从电网吸收功率。
    Constraints = [Constraints, P_fr_charge==P_fr_wind_ch+P_fr_pv_ch];
    Constraints = [Constraints, 0<=P_fr_charge, P_fr_charge<=repmat(P_fr_es_max,1,T).*u_fr_ch];
    Constraints = [Constraints, 0<=P_fr_discharge, P_fr_discharge<=repmat(P_fr_es_max,1,T).*u_fr_dis];
    Constraints = [Constraints, E_fr(:,2:T+1)==repmat(1-friendlyData.SELF_DISCHARGE,1,T).*E_fr(:,1:T) + ...
        repmat(friendlyData.ETA_CHARGE,1,T).*P_fr_charge*Delta_t - ...
        repmat(1./friendlyData.ETA_DISCHARGE,1,T).*P_fr_discharge*Delta_t];
    Constraints = [Constraints, repmat(E_fr_min,T+1,1)<=E_fr(:), E_fr(:)<=repmat(E_fr_upper,T+1,1)];
    Constraints = [Constraints, E_fr(:,T+1)==E_fr(:,1)];
end
P_fr_unit = P_fr_wind_out+P_fr_pv_out+P_fr_discharge;
P_fr = A_fr*P_fr_unit;

% -------------------- 3.10 核电约束 --------------------
% PDF 2.4.1：核裂变产汽，基荷为主；检修外生，出力可有限调节。
u_nuc = 1-m_nuc;
Constraints = [Constraints, repmat(P_nuc_min,1,T).*u_nuc <= P_nuc];
Constraints = [Constraints, P_nuc <= repmat(P_nuc_max,1,T).*u_nuc];
P_nuc_previous = [P_nuc_0, P_nuc(:,1:T-1)];
m_nuc_previous = [m_nuc_0, m_nuc(:,1:T-1)];

% 检修边界按PDF以M=Pmax放松正常爬坡。
M_nuc = repmat(P_nuc_max,1,T).*(m_nuc+m_nuc_previous);
Constraints = [Constraints, P_nuc-P_nuc_previous <= repmat(RU_nuc,1,T)+M_nuc];
Constraints = [Constraints, P_nuc_previous-P_nuc <= repmat(RD_nuc,1,T)+M_nuc];

% -------------------- 3.11 光热约束（PDF 2.4.2） --------------------
% 聚光集热、储热放热驱动汽轮机；含储热平衡、出力与爬坡。
if N_csp>0
    Constraints = [Constraints, Q_csp_in>=0, Q_csp_out>=0, Q_csp_curt>=0, Q_csp_pg>=0];
    Constraints = [Constraints, Q_csp_in<=repmat(cspData.HEAT_CH_MAX,1,T).*u_csp_in];
    Constraints = [Constraints, Q_csp_out<=repmat(cspData.HEAT_DIS_MAX,1,T).*u_csp_out];
    Constraints = [Constraints, Q_csp_in<=Q_csp_sf];
    Constraints = [Constraints, E_csp(:,2:T+1)==repmat(1-cspData.HEAT_LOSS,1,T).*E_csp(:,1:T) + ...
        repmat(cspData.HEAT_ETA_IN,1,T).*Q_csp_in*Delta_t - ...
        repmat(1./cspData.HEAT_ETA_OUT,1,T).*Q_csp_out*Delta_t];
    Constraints = [Constraints, repmat(cspData.HEAT_MIN,T+1,1)<=E_csp(:)];
    Constraints = [Constraints, E_csp(:)<=repmat(cspData.HEAT_MAX,T+1,1)];
    Constraints = [Constraints, E_csp(:,T+1)==E_csp(:,1)];
    Constraints = [Constraints, Q_csp_pg==Q_csp_sf-Q_csp_curt-Q_csp_in+Q_csp_out];
    Constraints = [Constraints, P_csp_unit==repmat(eta_csp,1,T).*Q_csp_pg];
    u_csp_previous = [u_csp_0,u_csp(:,1:T-1)];
    P_csp_previous = [P_csp_0,P_csp_unit(:,1:T-1)];
    Constraints = [Constraints, u_csp-u_csp_previous==v_csp-w_csp, v_csp+w_csp<=1];
    Constraints = [Constraints, 0<=P_csp_unit, P_csp_unit<=repmat(P_csp_max,1,T).*u_csp];
    Constraints = [Constraints, P_csp_unit-P_csp_previous<= ...
        repmat(cspData.RAMP_LIMIT_UP,1,T).*u_csp_previous + ...
        repmat(cspData.START_RAMP,1,T).*(u_csp-u_csp_previous)];
    Constraints = [Constraints, P_csp_previous-P_csp_unit<= ...
        repmat(cspData.RAMP_LIMIT_DOWN,1,T).*u_csp + ...
        repmat(cspData.STOP_RAMP,1,T).*(u_csp_previous-u_csp)];
end
P_csp = A_csp*P_csp_unit;

% -------------------- 3.12 省内断面约束 --------------------
% PDF 2.5.2：省内分区等效通道，双向功率受通道容量约束。
Constraints = [Constraints, -repmat(P_line_reverse,1,T) <= P_line];
Constraints = [Constraints, P_line <= repmat(P_line_forward,1,T)];
P_tr = A_line*P_line;                      % 分区净受入，全省各区之和为0

% -------------------- 3.13 省间互济约束（PDF 2.5.3） --------------------
% 省间联络通道按单一有符号功率建模，目标中按绝对值计惩罚。
if useInterprovincial && N_inter>0
    Constraints = [Constraints, -repmat(interReverse,1,T)<=F_inter, F_inter<=repmat(interForward,1,T)];
    Constraints = [Constraints, F_inter_abs>=0, F_inter_abs>=F_inter, F_inter_abs>=-F_inter];
end
P_inter = A_inter*F_inter;                 % 两端分区反号计入，同一通道只建一个变量
P_inter_province = A_province*P_inter;     % 各省净受入由实际通道汇总，不额外产生电量

% -------------------- 3.14 企业需求响应约束（需求响应.docx 2.6） --------------------
% 邀约已乘入转出/削减上限；转入上限独立，不乘邀约标记。
% 关闭时将企业转移和削减全部置零，保持结果与绘图字段兼容。
if ~useDemandResponse
    Constraints=[Constraints,P_shift_out_enterprise==0,P_shift_in_enterprise==0,P_cut_enterprise==0];
end
Constraints=[Constraints,0<=P_shift_out_enterprise,P_shift_out_enterprise<=P_dr_out_max];
Constraints=[Constraints,0<=P_shift_in_enterprise,P_shift_in_enterprise<=P_dr_in_max];
Constraints=[Constraints,0<=P_cut_enterprise,P_cut_enterprise<=P_dr_cut_max];
for i=1:N_dr
    edgeCount=numel(shiftFrom{i});
    outMap=sparse(shiftFrom{i},(1:edgeCount)',ones(edgeCount,1),T,edgeCount);
    inMap=sparse(shiftTo{i},(1:edgeCount)',ones(edgeCount,1),T,edgeCount);
    if edgeCount>0,Constraints=[Constraints,P_shift_pair{i}>=0];end
    Constraints=[Constraints,P_shift_out_enterprise(i,:)'==outMap*P_shift_pair{i}];
    Constraints=[Constraints,P_shift_in_enterprise(i,:)'==inMap*P_shift_pair{i}];
    % 同一组同日有向边自动保证每家企业每日转入=转出，不重复添加等式。
    for d=1:Nday
        periods=find(dateshift(Time,'start','day')==Day(d));
        Constraints=[Constraints,sum(P_cut_enterprise(i,periods))*Delta_t<=E_dr_cut_day_max(i,d)];
    end
end
% 年度预算不按短周期时长缩放；后续跨独立窗口运行时应扣除已用年度预算。
Constraints=[Constraints,sum(P_cut_enterprise,2)*Delta_t<=drEnterpriseData.AnnualCutEnergy_W10kWh];

% -------------------- 3.15 负荷及分区功率平衡 --------------------
% PDF 2.7.1：分区发电+储能净出力+省内/省间交换=响应后净负荷。
P_G = A_th*P_th + A_gas*P_gas + A_nuc*P_nuc + A_bio*P_bio + ...
    P_hyd + P_wind + P_pv + P_csp + P_fr;
P_sto = P_es_dis-P_es_ch + A_ps*(P_ps_gen-P_ps_pump) + ...
    A_h2*(P_h2_discharge-P_h2_charge)+A_caes*(P_caes_discharge-P_caes_charge);
P_D = P_load-P_shift_out+P_shift_in-P_cut;
Constraints = [Constraints, P_D>=0, 0<=P_shed];
% 不设切负荷比例限额，仅保留切除量不超过响应后负荷的物理边界。
Constraints = [Constraints, P_shed<=P_D];
% 对每个分区r、每个时段t建立平衡；不只约束第1个分区。
Constraints = [Constraints, P_G+P_sto+P_tr+P_inter+P_trans+P_shed == P_D];
% 抽水已在P_sto扣除，弃电不进入实际P_G，均不在平衡式重复扣除。

% -------------------- 3.16 新能源利用率（PDF 2.7.2） --------------------
% 省级新能源弃电量不超上限；采用交叉相乘避免除零。
P_RE_available = A_province*(P_wind_available+P_pv_available + ...
    A_fr*(P_fr_wind_available+P_fr_pv_available));
P_RE_curt = A_province*(P_wind_curt+P_pv_curt + A_fr*(P_fr_wind_curt+P_fr_pv_curt));
Constraints = [Constraints, sum(P_RE_curt,2)*Delta_t <= ...
    (1-renewableUtilizationMin).*sum(P_RE_available,2)*Delta_t];

% -------------------- 3.17 CO2排放总量（PDF 2.7.3） --------------------
% 煤电按六节点分段排放、气电线性排放，省级总量不超上限。
CO2_gas = repmat(CO2_gas_factor,1,T).*P_gas; % t/h
CO2_province = sum(A_province*(A_th*CO2_th+A_gas*CO2_gas),2)*Delta_t;
Constraints = [Constraints, CO2_province<=CO2Limit];

% -------------------- 3.18 周负荷峰值与备用（PDF 2.7.4） --------------------
% 按周负荷峰值确定热/冷备用需求，保证系统容量充裕度。
R_hot_province = A_province*(A_th*R_th_hot+A_gas*R_gas_hot + ...
    A_hyd_res*R_hyd_hot+A_ps*R_ps_hot+A_es*R_es_hot+A_h2*R_h2_hot+A_caes*R_caes_hot);
R_cold_province = A_province*(A_th*R_th_cold+A_gas*R_gas_cold);
% 基准备用需求始终保留用于盈缺分析；开关只决定是否强制满足。
HotReserveRequired = repmat(hotReserveRatio,1,T).*P_week_peak;
ColdReserveRequired = repmat(coldReserveRatio,1,T).*P_week_peak;
if useHotReserveRequirement
    Constraints = [Constraints, R_hot_province>=HotReserveRequired];
end
if useColdReserveRequirement
    Constraints = [Constraints, R_cold_province>=ColdReserveRequired];
end

%% 四、目标函数
% PDF第1章：min F=发电+储能+需求响应+弃电+失负荷+省间互济六项成本。
% 省内分区交换仅受通道容量约束，不计入运行成本。
% -------------------- 4.1 煤电成本 --------------------
C_th_fuel = Delta_t*sum(F_th(:));
C_th_start = sum(c_th_start'*v_th);
C_th_stop = sum(c_th_stop'*w_th);
C_th_FOM = sum(c_th_FOM.*P_th_rated);
C_th_CO2 = c_CO2*Delta_t*sum(CO2_th(:));
C_th_SO2 = c_SO2*Delta_t*sum(SO2_th_factor'*P_th);
C_th_NOX = c_NOX*Delta_t*sum(NOX_th_factor'*P_th);
C_th_dust = c_dust*Delta_t*sum(dust_th_factor'*P_th);
C_th = C_th_fuel+C_th_start+C_th_stop+C_th_FOM+C_th_CO2+C_th_SO2+C_th_NOX+C_th_dust;

% -------------------- 4.2 气电成本 --------------------
C_gas_gen = Delta_t*sum(c_gas_gen'*P_gas);
C_gas_start = sum(c_gas_start'*v_gas);
C_gas_stop = sum(c_gas_stop'*w_gas);
C_gas_FOM = sum(c_gas_FOM.*P_gas_rated);
C_gas_CO2 = c_CO2*Delta_t*sum(CO2_gas(:));
C_gas = C_gas_gen+C_gas_start+C_gas_stop+C_gas_FOM+C_gas_CO2;

% -------------------- 4.3 生物质成本 --------------------
C_bio_gen = Delta_t*sum(c_bio_gen'*P_bio);
C_bio_FOM = sum(c_bio_FOM.*P_bio_rated);
C_bio_start=sum(c_bio_start'*v_bio);
C_bio_stop=sum(c_bio_stop'*w_bio);
C_bio = C_bio_gen+C_bio_start+C_bio_stop+C_bio_FOM;

% -------------------- 4.4 水电成本 --------------------
% PDF水电仅计固定运维；库容式水电另计弃水惩罚。
C_hyd = fixedCostScale*sum(hydRorData.FOM_COST_PERIOD.*hydRorData.CAP) + ...
    fixedCostScale*sum(hydResData.FOM_COST_PERIOD.*hydResData.CAP);
C_hyd_curt = c_hyd_curt*sum(E_hyd_curt);

% -------------------- 4.5 电化学储能成本 --------------------
C_es_degrade = Delta_t*sum(c_es_degrade'*(P_es_charge+P_es_discharge));
C_es_FOM = sum(c_es_FOM.*P_es_max+c_es_energy_FOM.*E_es_max);
C_es = C_es_degrade+C_es_FOM;

% -------------------- 4.6 抽水蓄能成本 --------------------
C_ps = sum(c_ps_FOM.*P_ps_max);             % PDF仅计固定运维，不增加抽蓄启停成本

% -------------------- 4.7 风电成本 --------------------
C_wind_on = fixedCostScale*sum(windOnData.FOM_COST_PERIOD.*windOnData.('装机容量_W10k'));
C_wind_off = fixedCostScale*sum(windOffData.FOM_COST_PERIOD.*windOffData.('装机容量_W10k'));
C_wind = C_wind_on+C_wind_off;
C_wind_curt = c_wind_curt*Delta_t*sum(P_wind_curt(:));

% -------------------- 4.8 光伏成本 --------------------
C_pv = sum(c_pv_FOM.*PV_capacity);
C_pv_curt = c_pv_curt*Delta_t*sum(P_pv_curt(:));

% -------------------- 4.9 新能源友好电站成本 --------------------
C_fr_degrade = Delta_t*sum(c_fr_degrade'*(P_fr_charge+P_fr_discharge));
C_fr_FOM = fixedCostScale*sum(friendlyData.WIND_FOM_PERIOD.*friendlyData.WIND_CAP + ...
    friendlyData.PV_FOM_PERIOD.*friendlyData.PV_CAP + ...
    friendlyData.FOM_COST_PERIOD.*P_fr_es_max + friendlyData.FOM_ENERGY_PERIOD.*E_fr_max);
C_fr = C_fr_degrade+C_fr_FOM;
C_fr_curt = Delta_t*(c_wind_curt*sum(P_fr_wind_curt(:))+c_pv_curt*sum(P_fr_pv_curt(:)));

% -------------------- 4.10 核电成本 --------------------
C_nuc_gen = Delta_t*sum(c_nuc_gen'*P_nuc);
C_nuc_FOM = sum(c_nuc_FOM.*P_nuc_max);
C_nuc = C_nuc_gen+C_nuc_FOM;

% -------------------- 4.11 光热成本 --------------------
C_csp = costScale*Delta_t*sum(cspData.GEN_COST'*P_csp_unit) + ...
    fixedCostScale*sum(cspData.FOM_COST_PERIOD.*P_csp_max);

% -------------------- 4.12 需求响应成本 --------------------
C_DR = Delta_t*sum(drEnterpriseData.ShiftCost'*P_shift_in_enterprise) + ...
    Delta_t*sum(drEnterpriseData.CutCost'*P_cut_enterprise) + ...
    double(useDemandResponse)*fixedCostPeriodRatio*sum(drEnterpriseData.FixedCost_YuanYear);

% -------------------- 4.13 排放成本 --------------------
C_CO2 = C_th_CO2+C_gas_CO2;                % 已分别计入煤电、气电，汇总仅供输出
C_pollution = C_th_SO2+C_th_NOX+C_th_dust;

% -------------------- 氢储能及压缩空气储能成本 --------------------
% 更换成本/寿命电量形成氢储能单位吞吐成本；固定运维折算到本周期。
C_h2_variable=Delta_t*sum(h2Data.EL_VAR_COST'*P_h2_charge+h2Data.FC_VAR_COST'*P_h2_discharge);
h2FOMUnit=fixedCostScale*(h2Data.EL_FOM.*h2Data.EL_POWER+h2Data.TANK_FOM.*h2Data.TANK_KG+h2Data.FC_FOM.*h2Data.FC_POWER);
C_h2_FOM=sum(h2FOMUnit); C_h2=C_h2_variable+C_h2_FOM;
C_caes_variable=Delta_t*sum(caesData.CH_COST'*P_caes_charge+caesData.DIS_COST'*P_caes_discharge);
caesFOMUnit=fixedCostScale*(caesData.FOM_COST_PERIOD.*caesData.CAP+caesData.FOM_ENERGY_PERIOD.*caesData.ENERGY_W10KWH);
C_caes_FOM=sum(caesFOMUnit); C_caes=C_caes_variable+C_caes_FOM;

% -------------------- 4.14 系统成本与总目标 --------------------
C_gen = C_th+C_gas+C_nuc+C_bio+C_wind+C_pv+C_hyd+C_csp+C_fr;
C_sto = C_ps+C_es+C_h2+C_caes;
C_curt = C_wind_curt+C_pv_curt+C_hyd_curt+C_fr_curt;
C_shed = c_shed*Delta_t*sum(P_shed(:));
C_inter = Delta_t*sum(interPrice'*F_inter_abs);
Objective = C_gen+C_sto+C_DR+C_curt+C_shed+C_inter; % 与PDF六项总目标一致，排放已计入C_gen
% 固定运维按本周期参数计入；投资年化成本见4.15，不进入目标函数。

% -------------------- 4.15 投资年化成本（仅用于度电成本，不进入目标函数） --------------------
% 装机为给定输入，投资年化是与调度无关的常数；放入Objective不改变调度，只会改变求解间隙口径。
% 年化投资=单位投资×容量×资本回收系数CRF，CRF=r/(1-(1+r)^-n)；与固定运维一样按T/8760折算到本周期。
% 储能及友好站储能沿用表内POWER_COST/ENERGY_COST（单位功率/能量投资）；INV_COST填0即不计该机组投资。
discountRate = systemData.Value(parameter == "discountRate");
assert(isscalar(discountRate) && discountRate>=0,'系统参数缺少有效的discountRate。');
Inv_th = annualized_investment(thData.INV_COST,P_th_rated,thData.LIFETIME,discountRate,fixedCostScale);
Inv_gas = annualized_investment(gasData.INV_COST,P_gas_rated,gasData.LIFETIME,discountRate,fixedCostScale);
Inv_bio = annualized_investment(bioData.INV_COST,P_bio_rated,bioData.LIFETIME,discountRate,fixedCostScale);
Inv_nuc = annualized_investment(nucData.INV_COST,P_nuc_max,nucData.LIFETIME,discountRate,fixedCostScale);
% 以下均为逐台列向量；水电先径流式后库容式。
Inv_hyd = [annualized_investment(hydRorData.INV_COST,hydRorData.CAP,hydRorData.LIFETIME,discountRate,fixedCostScale); ...
    annualized_investment(hydResData.INV_COST,hydResData.CAP,hydResData.LIFETIME,discountRate,fixedCostScale)];
Inv_wind_on = annualized_investment(windOnData.INV_COST,windOnData.('装机容量_W10k'),windOnData.LIFETIME,discountRate,fixedCostScale);
Inv_wind_off = annualized_investment(windOffData.INV_COST,windOffData.('装机容量_W10k'),windOffData.LIFETIME,discountRate,fixedCostScale);
Inv_pv = annualized_investment(pvData.INV_COST,PV_capacity,pvData.LIFETIME,discountRate,fixedCostScale);
Inv_csp = annualized_investment(cspData.INV_COST,P_csp_max,cspData.LIFETIME,discountRate,fixedCostScale);
Inv_ps = annualized_investment(psData.INV_COST,P_ps_max,psData.LIFETIME,discountRate,fixedCostScale);
Inv_es = annualized_investment(esData.POWER_COST,P_es_max,esData.LIFETIME,discountRate,fixedCostScale) + ...
    annualized_investment(esData.ENERGY_COST,E_es_max,esData.LIFETIME,discountRate,fixedCostScale);
Inv_fr = annualized_investment(friendlyData.WIND_INV_COST,friendlyData.WIND_CAP,friendlyData.WIND_LIFETIME,discountRate,fixedCostScale) + ...
    annualized_investment(friendlyData.PV_INV_COST,friendlyData.PV_CAP,friendlyData.PV_LIFETIME,discountRate,fixedCostScale) + ...
    annualized_investment(friendlyData.POWER_COST,P_fr_es_max,friendlyData.ES_LIFETIME,discountRate,fixedCostScale) + ...
    annualized_investment(friendlyData.ENERGY_COST,E_fr_max,friendlyData.ES_LIFETIME,discountRate,fixedCostScale);

Inv_h2=annualized_investment(h2Data.INV_COST,h2Data.FC_POWER,h2Data.LIFETIME,discountRate,fixedCostScale);
Inv_caes=annualized_investment(caesData.INV_COST,caesData.CAP,caesData.LIFETIME,discountRate,fixedCostScale);

fprintf('约束已建立，开始调用%s求解器。\n', solverName);

%% 五、快速求解：截断时域分窗确定离散状态，再做全周期LP
% 每窗只把[窗口首-回看, 窗口末+前瞻]内的列作为决策变量，其余列按当前全周期解代入右端项，
% 只含代入列的约束由当前解满足而删除。跨窗电量/碳预算自动变为剩余预算，前瞻末端SOC取当前解；
% 前瞻段整数连续松弛。当前解始终满足全周期约束，逐窗只替换可调列。
% 累计启停次数在窗口改动后其后各值整体平移，每台机组设一个平移量，最小开停机递推保持精确。
% 固定煤电分段状态会限制出力所属区间；quickReleaseSegments在其余状态确定后逐窗重选分段。
solveTimer = tic;
[gurobiModel,~,exportDiagnostic,internalModel] = export(Constraints,Objective,sdpsettings('solver','gurobi'));
assert(~isempty(gurobiModel),'Gurobi模型导出失败。');
usedVariables = internalModel.used_variables;
nColumn = numel(usedVariables);
% 统一为列向量，便于按列/行截取子模型。
if ~isfield(gurobiModel,'lb') || isempty(gurobiModel.lb), gurobiModel.lb=zeros(nColumn,1); end
if ~isfield(gurobiModel,'ub') || isempty(gurobiModel.ub), gurobiModel.ub=inf(nColumn,1); end
if numel(gurobiModel.sense)==1, gurobiModel.sense=repmat(gurobiModel.sense,size(gurobiModel.A,1),1); end
if numel(gurobiModel.vtype)==1, gurobiModel.vtype=repmat(gurobiModel.vtype,nColumn,1); end
gurobiModel.obj=full(gurobiModel.obj(:));gurobiModel.rhs=full(gurobiModel.rhs(:));
gurobiModel.lb=full(gurobiModel.lb(:));gurobiModel.ub=full(gurobiModel.ub(:));
gurobiModel.sense=gurobiModel.sense(:);gurobiModel.vtype=gurobiModel.vtype(:);
isIntegerColumn = gurobiModel.vtype=='B' | gurobiModel.vtype=='I';
% 每列所属小时；0表示与具体小时无关（周期弃水、调峰配对、建模辅助变量），各窗始终可调。
columnHour = zeros(nColumn,1);
countGroup = zeros(nColumn,1);            % 累计启停次数所属机组编号
isSegmentColumn = false(nColumn,1);       % 煤电分段状态z_th
columnByVariable=zeros(max(usedVariables),1);
columnByVariable(usedVariables)=1:nColumn;
hourBlocks = {R_h2_hot,R_caes_hot,m_th,v_th_mt,P_h2_charge,P_h2_discharge,u_h2_ch,P_caes_charge,P_caes_discharge,u_caes_ch,P_th,u_th,v_th,w_th,R_th_hot,R_th_cold,F_th,CO2_th, ...
    P_gas,u_gas,v_gas,w_gas,R_gas_hot,R_gas_cold,P_bio,u_bio,v_bio,w_bio,P_hyd_ror,P_hyd_res,R_hyd_hot, ...
    P_es_charge,P_es_discharge,u_es_ch,R_es_hot,P_ps_gen,P_ps_pump,u_ps_gen,u_ps_pump, ...
    u_ps_area_gen,u_ps_area_pump,R_ps_hot,P_wind_on,P_wind_off,P_wind_on_curt,P_wind_off_curt, ...
    P_pv,P_pv_curt,P_fr_wind_out,P_fr_wind_ch,P_fr_wind_curt,P_fr_pv_out,P_fr_pv_ch,P_fr_pv_curt, ...
    P_fr_charge,P_fr_discharge,u_fr_ch,P_nuc,P_csp_unit,u_csp,v_csp,w_csp, ...
    Q_csp_in,Q_csp_out,Q_csp_curt,Q_csp_pg,u_csp_in,P_shed,P_line, ...
    P_shift_out_enterprise,P_shift_in_enterprise,P_cut_enterprise, ...
    F_inter,F_inter_abs};
countBlocks = {V_th_count,W_th_count,V_gas_count,W_gas_count,MT_th_count,V_bio_count,W_bio_count};
energyBlocks = {E_es,E_ps,E_fr,E_csp,H_h2,E_caes};
segmentFirst = numel(hourBlocks)+numel(delta_th)+1;
nHourBlock = numel(hourBlocks)+numel(delta_th)+numel(z_th);
allBlocks = [hourBlocks,reshape(delta_th,1,[]),reshape(z_th,1,[]),countBlocks,energyBlocks];
for b=1:numel(allBlocks)
    block=allBlocks{b};
    if isempty(block) || ~isa(block,'sdpvar'), continue; end
    % 一次性映射整块变量，避免逐小时ismember反复扫描数百万模型列。
    ids=getvariables(block);basis=getbase(block);
    [expressionRow,variablePosition]=find(basis(:,2:end));
    variableId=reshape(ids(variablePosition),[],1);expressionRow=expressionRow(:);
    inModel=variableId<=numel(columnByVariable);
    idx=zeros(size(variableId));idx(inModel)=columnByVariable(variableId(inModel));
    valid=idx>0;idx=idx(valid);expressionRow=expressionRow(valid);
    hour=ceil(expressionRow/size(block,1));
    % 累计量与能量为T+1列：第c列为第c-1小时末，归入第c-1小时，首列归第1小时。
    if b>nHourBlock, hour=max(1,hour-1); end
    columnHour(idx)=hour;
    if b>=segmentFirst && b<=nHourBlock, isSegmentColumn(idx)=true; end
    if b>nHourBlock && b<=nHourBlock+numel(countBlocks)
        countGroup(idx)=b*1e6+mod(expressionRow-1,size(block,1))+1;
    end
end
% 企业转移边按其两端较早小时归入窗口；回看范围覆盖转移距离，避免全年转移边都被当成全局变量。
for i=1:N_dr
    if isempty(P_shift_pair{i}),continue;end
    ids=getvariables(P_shift_pair{i});basis=getbase(P_shift_pair{i});
    [expressionRow,variablePosition]=find(basis(:,2:end));
    idx=columnByVariable(ids(variablePosition));valid=idx>0;
    edgeHour=min(shiftFrom{i},shiftTo{i});columnHour(idx(valid))=edgeHour(expressionRow(valid));
end
maintenanceIds=getvariables(v_th_mt);
maintenanceCols=columnByVariable(maintenanceIds);maintenanceCols=maintenanceCols(maintenanceCols>0);
clear columnByVariable basis block ids variableId expressionRow idx hour allBlocks;
isSegmentColumn=isSegmentColumn & isIntegerColumn;
assert(all(columnHour(isIntegerColumn)>0),'存在未映射小时的整数变量，停止快速求解。');
fprintf('模型%d列，其中与小时无关、各窗保留%d列。\n',nColumn,sum(columnHour==0));
% 二次项和一般约束无法按列代入，此时各窗回退全周期模型。
quickCanTruncate=true;
for f={'Q','quadcon','sos','pwlobj','genconmax','genconmin','genconabs','genconand','genconor','genconind','genconpwl'}
    if isfield(gurobiModel,f{1}) && ~isempty(gurobiModel.(f{1})) && ...
            ~(isnumeric(gurobiModel.(f{1})) && nnz(gurobiModel.(f{1}))==0)
        quickCanTruncate=false;
    end
end
if ~quickCanTruncate, warning('模型含二次项或一般约束，截断子模型不适用，各窗回退全周期模型。'); end
maxUpDown=max([0;T_th_up(:);T_th_down(:);T_gas_up(:);T_gas_down(:);T_bio_up(:);T_bio_down(:)]);
if quickLookaheadHours<maxUpDown
    warning('前瞻%d小时小于最长最小开停机%d小时，窗口末启停会受前瞻外已代入状态限制。',quickLookaheadHours,maxUpDown);
end
quickParams=struct('OutputFlag',1,'Threads',solverThreads,'Seed',solverSeed,'Method',1, ...
    'MIPGap',quickWindowGap,'MIPFocus',1,'Heuristics',0.2,'DualReductions',0, ...
    'LogFile',fullfile(inputDir,'gurobi_hainan_quick_last.log'));
% 按输入内容和求解设置匹配断点，防止把其他算例状态混入当前模型。
checkpointDir=fullfile(projectDir,'快速求解断点_Gurobi');
if ~exist(checkpointDir,'dir'),mkdir(checkpointDir);end
checkpointFile=fullfile(checkpointDir,sprintf('hainan_%s_%dh.mat',datestr(Time(1),'yyyymmddHHMM'),T));
signatureFiles={unitFile,systemFile,profileFile,enterpriseFile};
if strlength(string(coalMaintenanceStateFile))>0,signatureFiles{end+1}=coalMaintenanceStateFile;end
signature=quick_input_signature(signatureFiles, ...
    [T,quickWindowHours,quickStepHours,quickWindowWork,quickWindowGap,solverThreads,solverSeed, ...
    quickLookaheadHours,quickBackHours,quickLPMethod,quickCanTruncate]);
signature=[signature,'_h2CaesReserve_v1_bioCommitment_v1_gasHeating_v1_coalMaintenance_cross_v2_trunc_enterprise_v3'];
signature=[signature,sprintf('_free_initial_v1_DR%d',useDemandResponse)]; % 开关变化时禁止复用旧断点
signature=[signature,sprintf('_nucInitFull_v1_reserve_H%d_C%d',useHotReserveRequirement,useColdReserveRequirement)]; % 备用下限变化时重新计算
quickWindowStats=[];quickNextFirst=1;quickPriorSeconds=0;quickLowerBound=NaN;quickLPWork=0;
checkpointLoaded=false;
if quickResume && isfile(checkpointFile)
    cp=load(checkpointFile);
    if isfield(cp,'signature') && strcmp(cp.signature,signature) && numel(cp.startSolution)==numel(usedVariables)
        startSolution=cp.startSolution;quickNextFirst=cp.quickNextFirst;
        quickWindowStats=cp.quickWindowStats;quickLowerBound=cp.quickLowerBound;
        quickLPWork=cp.quickLPWork;quickPriorSeconds=cp.quickPriorSeconds;
        checkpointLoaded=true;
        fprintf('断点匹配，从第%d小时继续；已有%d个窗口。\n',quickNextFirst,size(quickWindowStats,1));
    else
        fprintf('断点与输入或设置不一致，本次从头计算。\n');
    end
end
% 全周期松弛LP提供下界；之后优化检修、滚动启停，最后进行固定状态LP。
lpParams=struct('OutputFlag',1,'Threads',solverThreads,'Method',quickLPMethod,'Seed',solverSeed, ...
    'LogFile',fullfile(inputDir,'gurobi_hainan_quick_last.log'));
if ~checkpointLoaded
    relaxedModel=gurobiModel;relaxedModel.vtype(:)='C';
    lowerResult=gurobi(relaxedModel,lpParams);
    if ~strcmp(lowerResult.status,'OPTIMAL')
        warning('全周期LP状态%s，尚不能开始整数规划；检查求解日志。未生成全年结果。',lowerResult.status);
        save(fullfile(checkpointDir,'LP诊断.mat'),'signature','lowerResult','-v7.3');
        return;
    end
    quickLowerBound=lowerResult.objval;startSolution=lowerResult.x;
    if isfield(lowerResult,'work'),quickLPWork=lowerResult.work;end
    clear relaxedModel lowerResult;
end
% 先在全周期运行模型中确定连续检修（其余整数松弛），再滚动优化机组启停。
% 这是快速求解的分解近似；完整Constraints仍包含检修决策，未证明原MILP全局最优。
% 检修工期可跨多个滚动窗口，不能仅在72小时窗口内独立安排。
if ~checkpointLoaded && any(coalAllowedStart(:))
    maintenanceModel=gurobiModel;maintenanceModel.vtype(:)='C';
    maintenanceModel.vtype(maintenanceCols)='B';
    maintenanceParams=quickParams;maintenanceParams.WorkLimit=max(360,4*quickLPWork);
    fprintf('开始优化本周期煤电连续检修安排，其余运行整数暂时松弛。\n');
    maintenanceResult=gurobi(maintenanceModel,maintenanceParams);
    assert(isfield(maintenanceResult,'x') && quick_matrix_feasible(maintenanceModel,maintenanceResult.x,1e-4), ...
        '煤电检修安排阶段未获得可行解，请查看求解日志；没有采用无检修的替代结果。');
    startSolution=maintenanceResult.x;
    clear maintenanceModel maintenanceResult;
end
% 保存并继承检修安排；恢复断点时从已保存解重建相同的固定边界。
gurobiModel.lb(maintenanceCols)=round(startSolution(maintenanceCols));
gurobiModel.ub(maintenanceCols)=round(startSolution(maintenanceCols));
% 预算随子模型规模增长：截断子模型按其小时数占全周期比例折算LP工作量。
subShare=min(1,(quickBackHours+quickWindowHours+quickLookaheadHours)/T);
adaptiveFullWork=max(quickWindowWork,4*quickLPWork);
adaptiveWindowWork=max(quickWindowWork,4*quickLPWork*subShare);
fprintf('自适应窗口基础预算 %.1f work units（全周期回退%.1f）；LP工作量 %.1f。\n', ...
    adaptiveWindowWork,adaptiveFullWork,quickLPWork);
nAttempt=numel(quickRetryFactors)+quickCanTruncate;   % 截断各档预算之后再回退一次全周期模型
windowsThisRun=0;
for first=quickNextFirst:quickStepHours:T
    last=min(T,first+quickWindowHours-1);accepted=false;
    for attempt=1:nAttempt
        % 先增加预算；第3档起释放上一执行段，避免固定历史状态把后续锁死；最后回退全周期模型。
        useFull=~quickCanTruncate || attempt>numel(quickRetryFactors);
        budgetFactor=quickRetryFactors(min(attempt,numel(quickRetryFactors)));
        repairFirst=first;
        if attempt>=numel(quickRetryFactors),repairFirst=max(1,first-quickStepHours);end
        fixed=isIntegerColumn & columnHour<repairFirst;
        future=isIntegerColumn & columnHour>last;
        x0=startSolution;x0(fixed)=round(x0(fixed));
        windowModel=gurobiModel;
        windowModel.lb(fixed)=x0(fixed);windowModel.ub(fixed)=x0(fixed);
        windowModel.vtype(fixed | future)='C';
        if useFull
            freeCols=true(nColumn,1);shiftGroup=zeros(nColumn,1);
            budget=adaptiveFullWork*budgetFactor;modeName='全周期';
        else
            lo=max(1,repairFirst-quickBackHours);hi=min(T,last+quickLookaheadHours);
            freeCols=columnHour==0 | (columnHour>=lo & columnHour<=hi);
            shiftGroup=countGroup.*(columnHour>hi);
            budget=adaptiveWindowWork*budgetFactor;modeName='截断';
        end
        [windowModel,windowMap]=quick_submodel(windowModel,x0,freeCols,shiftGroup);
        params=quickParams;params.WorkLimit=budget;
        windowTimer=tic;
        fprintf('窗口%d-%dh，第%d次，%s子模型%d行×%d列，预算%.1f work。\n',first,last,attempt, ...
            modeName,size(windowModel.A,1),size(windowModel.A,2),budget);
        result=gurobi(windowModel,params);
        % 独立检查线性约束、变量界与当前整数条件，不能只看有无x。
        if isfield(result,'x') && all(isfinite(result.x)) && quick_matrix_feasible(windowModel,result.x,1e-4)
            xNew=quick_expand(x0,windowMap,result.x);
            active=isIntegerColumn & columnHour<=last;
            if all(abs(xNew(active)-round(xNew(active)))<1e-5)
                startSolution=xNew;accepted=true;
                gap=NaN;if isfield(result,'mipgap'),gap=result.mipgap;end
                quickWindowStats(end+1,:)=[first,last,repairFirst,sum(isIntegerColumn & ~fixed & ~future), ...
                    toc(windowTimer),gap,size(windowModel.A,1),size(windowModel.A,2),useFull];
                break;
            end
        end
        fprintf('窗口未获得可接受解，状态%s；继续恢复策略。\n',result.status);
    end
    clear windowModel windowMap;
    if accepted
        quickNextFirst=first+quickStepHours;
        if last==T,quickNextFirst=T+1;end
    else
        quickNextFirst=first;
    end
    priorSecondsSaved=quickPriorSeconds;quickPriorSeconds=quickPriorSeconds+toc(solveTimer);
    save([checkpointFile '.pending.mat'],'signature','startSolution','quickNextFirst', ...
        'quickWindowStats','quickLowerBound','quickLPWork','quickPriorSeconds','-v7.3');
    movefile([checkpointFile '.pending.mat'],checkpointFile,'f');
    quickPriorSeconds=priorSecondsSaved;
    if ~accepted
        diagnosticStatus=result.status;diagnosticWindow=[first,last];
        save(fullfile(checkpointDir,'窗口诊断.mat'),'diagnosticStatus','diagnosticWindow','params','signature');
        warning('窗口%d-%d小时暂未完成，进度已保存至%s。未输出全年结果；再次运行可从本窗口续算。',first,last,checkpointFile);
        return;
    end
    fprintf('已完成至第%d/%d小时；断点已保存。\n',min(T,quickNextFirst-1),T);
    windowsThisRun=windowsThisRun+1;
    if quickNextFirst>T,break;end
    if windowsThisRun>=quickStopAfterWindows
        fprintf('已按测试窗口数停止，全年未完成，可续算。\n');return;
    end
end

% 其余离散状态已定后，逐窗只重选煤电分段状态；以当前解为初始可行解，仅接受窗口成本下降。
% 该步不写断点，中断后重跑会从已完成的窗口断点直接进入本步。
quickSegmentStats=[];
if quickReleaseSegments && quickCanTruncate && any(isSegmentColumn)
    segParams=quickParams;segParams.MIPGap=quickSegmentGap;segParams.WorkLimit=adaptiveWindowWork;
    for first=1:quickWindowHours:T
        last=min(T,first+quickWindowHours-1);
        lo=max(1,first-quickBackHours);hi=min(T,last+quickLookaheadHours);
        x0=startSolution;x0(isIntegerColumn)=round(x0(isIntegerColumn));
        holdInteger=isIntegerColumn & ~(isSegmentColumn & columnHour>=first & columnHour<=last);
        segModel=gurobiModel;
        segModel.lb(holdInteger)=x0(holdInteger);segModel.ub(holdInteger)=x0(holdInteger);
        segModel.vtype(holdInteger)='C';
        freeCols=columnHour==0 | (columnHour>=lo & columnHour<=hi);
        [segModel,segMap]=quick_submodel(segModel,x0,freeCols,countGroup.*(columnHour>hi));
        baseCost=segModel.obj'*segModel.start;newCost=baseCost;segTimer=tic;
        result=gurobi(segModel,segParams);
        if isfield(result,'x') && all(isfinite(result.x)) && quick_matrix_feasible(segModel,result.x,1e-4)
            xNew=quick_expand(x0,segMap,result.x);
            if all(abs(xNew(isIntegerColumn)-round(xNew(isIntegerColumn)))<1e-5) && segModel.obj'*result.x<baseCost
                startSolution=xNew;newCost=segModel.obj'*result.x;
            end
        end
        quickSegmentStats(end+1,:)=[first,last,baseCost,newCost,toc(segTimer)];
        fprintf('分段重选%d-%dh：窗口成本%.6g→%.6g。\n',first,last,baseCost,newCost);
    end
    clear segModel segMap;
end

fixedModel=gurobiModel;
fixedModel.lb(isIntegerColumn)=round(startSolution(isIntegerColumn));
fixedModel.ub(isIntegerColumn)=round(startSolution(isIntegerColumn));
fixedModel.vtype(:)='C';
solverResult=gurobi(fixedModel,lpParams);
if ~strcmp(solverResult.status,'OPTIMAL')
    warning('固定状态LP未完成（%s），窗口断点已保留，未生成全年结果。',solverResult.status);return;
end
assign(recover(usedVariables),solverResult.x);
% 若快速固定状态造成缺电，开放缺电时刻前后12小时的离散状态进行局部修正。
% 尝试零失负荷；失败时保留原可行结果并明确报告，不声称已实现保供。
% 修正同样只求截断子模型；无法截断时仅在T≤720时求全周期修正。
quickRepairApplied=false;
shortHours=find(any(value(P_shed)>1e-4,1));
if ~isempty(shortHours) && (quickCanTruncate || T<=720)
    repairHours=false(T,1);nearHours=false(T,1);
    for h=shortHours
        repairHours(max(1,h-12):min(T,h+12))=true;
        nearHours(max(1,h-12-quickBackHours):min(T,h+12+quickLookaheadHours))=true;
    end
    freeInt=isIntegerColumn & columnHour>0;
    freeInt(freeInt)=repairHours(columnHour(freeInt));
    [~,shedColumns]=ismember(getvariables(P_shed),usedVariables);
    shedColumns=shedColumns(shedColumns>0);
    repairModel=fixedModel;
    repairModel.lb(freeInt)=gurobiModel.lb(freeInt);
    repairModel.ub(freeInt)=gurobiModel.ub(freeInt);
    repairModel.vtype(freeInt)=gurobiModel.vtype(freeInt);
    repairModel.ub(shedColumns)=0;
    x0=solverResult.x;
    if quickCanTruncate
        firstNear=find(nearHours,1);lastNear=find(nearHours,1,'last');
        mapped=columnHour>0;freeCols=columnHour==0;
        freeCols(mapped)=nearHours(columnHour(mapped));
        % 多个缺电段之间的累计启停次数也须可调，否则前段启停次数被锁定。
        freeCols=freeCols | (countGroup>0 & columnHour>=firstNear & columnHour<=lastNear);
        shiftGroup=countGroup.*(columnHour>lastNear);
    else
        freeCols=true(nColumn,1);shiftGroup=zeros(nColumn,1);
    end
    [repairModel,repairMap]=quick_submodel(repairModel,x0,freeCols,shiftGroup);
    repairParams=quickParams;repairParams.WorkLimit=2*adaptiveWindowWork;
    repairResult=gurobi(repairModel,repairParams);
    if isfield(repairResult,'x') && all(isfinite(repairResult.x)) && ...
            quick_matrix_feasible(repairModel,repairResult.x,1e-4)
        xNew=quick_expand(x0,repairMap,repairResult.x);
        previousResult=solverResult;
        fixedModel.lb(isIntegerColumn)=round(xNew(isIntegerColumn));
        fixedModel.ub(isIntegerColumn)=round(xNew(isIntegerColumn));
        fixedModel.ub(shedColumns)=0;
        solverResult=gurobi(fixedModel,lpParams);
        if strcmp(solverResult.status,'OPTIMAL')
            assign(recover(usedVariables),solverResult.x);
            quickRepairApplied=true;
        else
            warning('局部修正后的LP状态%s，保留修正前结果。',solverResult.status);
            solverResult=previousResult;
        end
    else
        warning('局部零失负荷修正未成功，快速结果仍有失负荷，需扩大窗口或用原版核查。');
    end
    clear repairModel repairMap;
elseif ~isempty(shortHours)
    warning('存在失负荷且模型无法截断，长周期不做全周期修正，仅报告。');
end
quickResidual=check(Constraints);
assert(all(isfinite(quickResidual)) && min(quickResidual)>=-1e-4,'快速解未通过原模型约束检查。');
quickGapBound=max(0,(solverResult.objval-quickLowerBound)/max(1,abs(solverResult.objval)));
solverResult.mipgap=quickGapBound; solverResult.objbound=quickLowerBound;
QuickSummary=struct('Mode','截断时域分窗固定全部离散状态+全周期LP','WindowHours',quickWindowHours, ...
    'StepHours',quickStepHours,'LookaheadHours',quickLookaheadHours,'BackHours',quickBackHours, ...
    'Truncated',quickCanTruncate,'OriginalIntegerCount',sum(isIntegerColumn),'FinalLPIntegerCount',0, ...
    'SolveSeconds',quickPriorSeconds+toc(solveTimer),'LowerBound',quickLowerBound,'GapToLPBound',quickGapBound, ...
    'MinConstraintResidual',min(quickResidual),'WindowStats',quickWindowStats);
QuickSummary.WindowStatsColumns={'首小时','末小时','释放起点','窗口整数数','秒','间隙','子模型行','子模型列','全周期回退'};
QuickSummary.SegmentStats=quickSegmentStats;
QuickSummary.SegmentStatsColumns={'首小时','末小时','原窗口成本','重选后窗口成本','秒'};
QuickSummary.RepairApplied=quickRepairApplied;
solution=struct('problem',0,'info','固定状态LP最优；原MILP未证明最优','solveroutput',struct('result',solverResult));
fprintf('快速求解 %.2f 秒，原整数%d，最终LP整数0，与全模型LP下界差距%.3f%%。\n', ...
    QuickSummary.SolveSeconds,QuickSummary.OriginalIntegerCount,100*quickGapBound);

fprintf('求解总耗时%.1f s。\n',toc(solveTimer));
% 超时不等于不可行；有经过残差检查的可行解时允许输出，并明确尚未证明最优。
solverResult = solution.solveroutput;
if isfield(solverResult,'result'), solverResult = solverResult.result; end
isProvenOptimal = false;     % 求解器在设定MIPGap内完成
if solution.problem~=0
    hasIncumbent = isfield(solverResult,'x') && ~isempty(solverResult.x) && ...
        all(isfinite(solverResult.x(:))) && isfinite(value(Objective));
    if solution.problem==3 && hasIncumbent
        constraintResidual = check(Constraints);
        if ~all(isfinite(constraintResidual)) || min(constraintResidual)<-1e-4
            fprintf('达到时限，但候选解未通过约束残差检查，不输出运行结果。\n');
            return;
        end
        fprintf('达到时限，输出当前可行解，尚未证明达到目标精度。\n');
        if isfield(solverResult,'mipgap'), fprintf('当前相对间隙：%.2f%%。\n',100*solverResult.mipgap); end
    elseif solution.problem==3
        fprintf('达到求解时限，尚无可用可行解；这不是不可行证明。详见同目录gurobi_hainan_last.log。\n');
        return;
    else
        fprintf('求解未正常完成：%s\n',solution.info);
        return;
    end
end

%% 六、结果输出
% 输入、决策变量及以下数值结果都保留在MATLAB工作区，便于直接查看。
P_th_result = value(P_th);
P_gas_result = value(P_gas);
P_ps_gen_result = value(P_ps_gen);
P_ps_pump_result = value(P_ps_pump);
E_ps_result = value(E_ps);
P_nuc_result = value(P_nuc);
P_bio_result = value(P_bio);
P_wind_result = value(P_wind);
P_wind_on_result = value(P_wind_on);
P_wind_off_result = value(P_wind_off);
P_wind_on_curt_result = value(P_wind_on_curt);
P_wind_off_curt_result = value(P_wind_off_curt);
P_pv_result = value(P_pv);
P_wind_curt_result = value(P_wind_curt);
P_pv_curt_result = value(P_pv_curt);
P_shed_result = value(P_shed);
P_tr_result = value(P_tr);
P_hyd_result = value(P_hyd);
P_csp_result = value(P_csp);
P_fr_result = value(P_fr);
P_h2_charge_result=value(P_h2_charge); P_h2_discharge_result=value(P_h2_discharge);
H_h2_result=value(H_h2); E_caes_result=value(E_caes);
P_caes_charge_result=value(P_caes_charge); P_caes_discharge_result=value(P_caes_discharge);
P_es_charge_result = value(P_es_charge);
P_es_discharge_result = value(P_es_discharge);
E_es_result = value(E_es);
E_csp_result = value(E_csp);
E_fr_result = value(E_fr);
P_shift_out_result = value(P_shift_out);
P_shift_in_result = value(P_shift_in);
P_cut_result = value(P_cut);
P_shift_out_enterprise_result=value(P_shift_out_enterprise);
P_shift_in_enterprise_result=value(P_shift_in_enterprise);
P_cut_enterprise_result=value(P_cut_enterprise);
P_inter_result = value(P_inter);
R_h2_hot_result=value(R_h2_hot); R_caes_hot_result=value(R_caes_hot);
R_hot_result = value(R_hot_province);
R_cold_result = value(R_cold_province);
CO2_result = value(CO2_province);
TotalCost = value(Objective);
BalanceResidual = value(P_G+P_sto+P_tr+P_inter+P_trans+P_shed-P_D);
fprintf('分区数：%d，仿真小时数：%d，总成本：%.3f元。\n', Narea, T, TotalCost);
fprintf('最大功率平衡残差：%.3g 万千瓦。\n', max(abs(BalanceResidual(:))));
REAvailableEnergy = sum(P_RE_available,2)*Delta_t;
RECurtailedEnergy = sum(value(P_RE_curt),2)*Delta_t;
RenewableUtilization = nan(Nprovince,1); % 无风光能量时，利用率没有定义
hasRenewable = REAvailableEnergy>0;
RenewableUtilization(hasRenewable) = 1-RECurtailedEnergy(hasRenewable)./REAvailableEnergy(hasRenewable);
fprintf('新能源利用率：%.2f%%，弃风光电量：%.3f 万千瓦时，失负荷：%.3f 万千瓦时。\n', ...
    100*RenewableUtilization(1),sum(RECurtailedEnergy),sum(P_shed_result(:))*Delta_t);
EnergyNotServed = sum(P_shed_result(:))*Delta_t; % 未供电量，万千瓦时，不是实际发电
% 切负荷电量占比：按本次完整仿真周期统计，分母为需求响应前的原始负荷电量。
% 仅统计P_shed，不包含企业需求响应削减P_cut；零负荷时占比无定义。
TotalLoadEnergy = sum(P_load(:))*Delta_t;       % 原始负荷需求电量，万千瓦时
LoadSheddingRatio = NaN;                   % 比例，0至1；无需求时保留NaN
if TotalLoadEnergy > 0
    LoadSheddingRatio = EnergyNotServed/TotalLoadEnergy;
end
LoadSheddingPercent = 100*LoadSheddingRatio; % 百分数，如1表示1%
fprintf('切负荷电量占比：%.6f%%（切负荷%.3f 万千瓦时 / 原始负荷需求%.3f 万千瓦时）。\n', ...
    LoadSheddingPercent,EnergyNotServed,TotalLoadEnergy);

% 需求响应电量占原始负荷：转移只计转出一次，转入不重复累计；削减不含失负荷。
DRShiftEnergy = sum(P_shift_out_enterprise_result(:))*Delta_t;
DRCutEnergy = sum(P_cut_enterprise_result(:))*Delta_t;
DRShiftPercent = NaN; DRCutPercent = NaN; DRParticipationPercent = NaN;
if TotalLoadEnergy>0
    DRShiftPercent = 100*DRShiftEnergy/TotalLoadEnergy;
    DRCutPercent = 100*DRCutEnergy/TotalLoadEnergy;
    DRParticipationPercent = DRShiftPercent+DRCutPercent;
end
fprintf('需求响应占原始负荷电量：转移 %.4f%%，削减 %.4f%%，合计参与 %.4f%%。\n', ...
    DRShiftPercent,DRCutPercent,DRParticipationPercent);
fprintf('转移电量 %.3f 万千瓦时，削减电量 %.3f 万千瓦时；转移不代表节电。\n',DRShiftEnergy,DRCutEnergy);

LossOfLoadHours = sum(any(P_shed_result>1e-4,1))*Delta_t;
MaxLoadShortfall = max(sum(P_shed_result,1));    % 全省最大同时缺口，万千瓦
fprintf('缺电小时：%.0f h，最大缺口：%.3f 万千瓦。\n',LossOfLoadHours,MaxLoadShortfall);
toc;

%% 七、统一绘图与分析导出
analysisOutputFolder = '分析结果_Gurobi快速';
run(fullfile(projectDir,'plot_hainan_results.m'));

function cost = annualized_investment(unitCost,capacity,lifetime,rate,periodScale)
% 逐台本周期年化投资（元，列向量）：单位投资×容量×资本回收系数，再乘固定费用折算系数（含T/8760）。
% 空白造价或寿命直接报错，不自动当作0；无资产的表返回0。
unitCost = unitCost(:); capacity = capacity(:); lifetime = lifetime(:);
assert(all(isfinite(unitCost)) && all(unitCost>=0),'投资成本须为非负数，空白不自动当作0。');
assert(all(isfinite(lifetime)) && all(lifetime>0),'经济寿命LIFETIME须为正数。');
if rate==0
    crf = 1./lifetime;
else
    crf = rate./(1-(1+rate).^(-lifetime));
end
cost = periodScale*(unitCost.*capacity.*crf);
end
function params = set_solver_budget(params,budget,deterministic)
% 确定性模式用WorkLimit（Gurobi工作量），否则用TimeLimit（墙钟秒）；只设其一。
if deterministic
    params.WorkLimit = budget;
else
    params.TimeLimit = budget;
end
end

function usedBudget = add_used_budget(usedBudget,result,solveTimer,deterministic)
% 确定性模式累计各次调用的Gurobi工作量；否则取本次求解开始至今的墙钟秒。
if deterministic
    if isfield(result,'work'), usedBudget = usedBudget+result.work; end
else
    usedBudget = toc(solveTimer);
end
end

function signature=quick_input_signature(files,settings)
% 原始输入内容摘要；同周期但输入变更时禁止使用旧断点。
md=java.security.MessageDigest.getInstance('SHA-256');
for k=1:numel(files)
    fid=fopen(files{k},'rb'); assert(fid>=0,'无法读取输入文件');
    bytes=fread(fid,inf,'*uint8');fclose(fid);md.update(bytes);
end
md.update(uint8(mat2str(settings,17)));
digest=typecast(md.digest(),'uint8');signature=lower(reshape(dec2hex(digest,2)',1,[]));
end

function [sub,map]=quick_submodel(model,x,freeCols,shiftGroup)
% 截断子模型：固定列按x代入右端项，只含固定列的约束由x满足而删除。
% shiftGroup>0且不在可调范围的列（窗口后累计启停次数）不固定取值，同组共用一个平移量，
% 窗口后两端均平移的递推行系数相消后自动删除，只留与窗口衔接的行。
n=numel(x);map.free=freeCols;map.nFree=nnz(freeCols);
if all(freeCols)
    sub=model;sub.start=x;map.G=sparse(n,0);return;
end
shiftCols=shiftGroup>0 & ~freeCols;
[~,~,groupIndex]=unique(shiftGroup(shiftCols));
nGroup=max([0;groupIndex(:)]);
map.G=sparse(find(shiftCols),groupIndex,1,n,nGroup);
xFixed=x;xFixed(freeCols)=0;
fixedPart=model.A*xFixed;
Afree=model.A(:,freeCols);
Ashift=model.A*map.G;
Ashift=Ashift.*(abs(Ashift)>1e-12);
rows=full(any(Afree,2) | any(Ashift,2));
sub.A=[Afree(rows,:),Ashift(rows,:)];
sub.rhs=model.rhs(rows)-fixedPart(rows);
sub.sense=model.sense(rows);
sub.obj=[model.obj(freeCols);map.G'*model.obj];
shiftLb=-inf(nGroup,1);shiftUb=inf(nGroup,1);
if nGroup>0
    shiftLb=accumarray(groupIndex(:),model.lb(shiftCols)-x(shiftCols),[nGroup 1],@max);
    shiftUb=accumarray(groupIndex(:),model.ub(shiftCols)-x(shiftCols),[nGroup 1],@min);
end
sub.lb=[model.lb(freeCols);shiftLb];sub.ub=[model.ub(freeCols);shiftUb];
sub.vtype=[model.vtype(freeCols);repmat('C',nGroup,1)];
if isfield(model,'modelsense'),sub.modelsense=model.modelsense;end
sub.start=[x(freeCols);zeros(nGroup,1)];
end

function x=quick_expand(x,map,xs)
% 子模型解写回全周期解：可调列直接替换，平移组整体加平移量。
x(map.free)=xs(1:map.nFree);
if size(map.G,2)>0, x=x+map.G*xs(map.nFree+1:end); end
end

function ok=quick_matrix_feasible(model,x,tol)
% 接受达到预算但已有可行解的窗口，同时拒绝数值不满足约束的候选解。
r=model.A*x-model.rhs;s=model.sense;
ok=all(x>=model.lb-tol) && all(x<=model.ub+tol) && ...
   all(abs(r(s=='='))<=tol) && all(r(s=='<')<=tol) && all(r(s=='>')>=-tol);
end


% -------------------- 需求响应实际作用绘图（本脚本局部函数） --------------------
