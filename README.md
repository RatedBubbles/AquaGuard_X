# AquaGuard X｜断流 × 水脉

**赛题 1 本地演示版 · 2026-11-27 · v0.9**

## v0.9 更新了什么

v0.9 = v0.3 的诊断与处置后端（下文全部保留）+ 新的总览界面：

| 新增 | 说明 |
|---|---|
| 三维城市管网 | three.js 渲染的线框城市与管网；点选管段时建筑自上而下消隐、管网抬升，突出漏点；可切换平面视图；按 F 全屏演示 |
| 混合智能定位面板 | 总览页直接展示融合 Top-6、每条的物理指纹名次和图网络名次、两法一致性（高 / 中 / 低）与补查提示 |
| AI 调度助手 | 一句话提问（“关掉 P07，医院还能保供吗”“漏点可能在哪”），助手调用水力求解器与融合诊断作答，并可把推演结果投到三维管网上；“生成抢修处置单”交给下面的处置 Agent |
| 统一的大模型配置 | 处置 Agent 和调度助手共用 `llm.py`：在 `ai_config.json` 或环境变量 `MAAS_API_KEY` 填一次 Key 即可 |
| 盲诊实验台 | 功能不变，配色与总览页统一 |

v0.3 原有说明如下。v0.3 按《AquaGuard_X 致命硬伤修复方案》完成两处修复，不推翻原有盲测工作：

1. **主方案改为“物理指纹 × 图神经网络”的学习式融合**：AI 不是取代物理，而是学“什么时候信物理、什么时候信图网络”，并把两法一致性变成置信度信号。
2. **接入华为云 MaaS 处置 Agent**：大模型当调度员，调用关阀分段、停水影响、巡检路线三个水力工具，输出可执行的处置单；没有 API Key 时自动走离线模板，演示不会卡住。

> **如实说明结果**：融合在 1,296 张盲测单上的 Top-3 是 **77.08%**，物理指纹是 **77.24%**，配对 McNemar 检验 **p=0.89**，没有显著提升；开发集交叉验证也没有任何融合规则超过物理。按修复方案里的预案，不硬调数字、不把主方案说成“更准”。混合智能的价值落在两处：**两法一致时的置信度信号**（一致 85.8% vs 分歧 58.1%），以及**后面的大模型处置 Agent**。

## 跑起来

- Windows：双击 `start_windows.bat`，或在项目目录执行下面两行。macOS/Linux 可用 `sh start_mac_linux.sh`。Python 3.10+；本次实测 Python 3.13，首次联网安装依赖。
- 总览 <http://127.0.0.1:8801/>：默认出题 P12，点 **启动智能推演** 看混合智能排序、两法一致性；左下方 **AI 处置单 → 生成处置单**，看工具调用与处置单。
- 盲诊实验台 <http://127.0.0.1:8801/static/blind.html>：点 **用这张测量单盲诊 → 揭晓模拟答案**；再点 **重放一次误判**，看小漏时三种方法如何一起犯错。
- 用 Ctrl+C 停止。

```sh
python -m pip install -r requirements.txt
python app.py
```

**接入华为云 MaaS 大模型**（可选，二选一）：

1. 打开项目根目录的 `ai_config.json`，把 `api_key` 填成 ModelArts Studio 控制台创建的 Key，`model` 填控制台里支持工具调用（Function Calling）的模型名，重启服务；
2. 或者设置环境变量（优先级高于文件）：

```powershell
$env:MAAS_API_KEY="你的Key"
$env:MAAS_MODEL="控制台显示的模型名"   # 不填默认 glm-5.2
python app.py
```

中国站 MaaS 的 OpenAI 兼容接口默认是 `https://api.modelarts-maas.com/openai/v1`，只在“西南-贵阳一”提供；模型名以控制台为准。`ai_config.json` 已写进 `.gitignore`，Key 不会进仓库。不填 Key 时页面右上角显示“离线规则引擎”，调度助手和处置单都由离线规则模板生成，数字同样来自工具。

> 已用 deepseek-v4.1-flash-1017 完成真实 MaaS 联调：ask 调用 localize，dispatch 调用 7 次工具；无 Key 或调用失败时自动回退离线模板。

## 修复包接入的两份代码

| 修复包原件 | 接入位置 | 本版做了什么 |
|---|---|---|
| `code/hybrid_fusion.py` | [`fusion.py`](fusion.py)、[`tools/export_fusion.py`](tools/export_fusion.py)、[`tools/fusion_dev_select.py`](tools/fusion_dev_select.py)、[`tools/fusion_eval.py`](tools/fusion_eval.py)、[`models/fusion.json`](models/fusion.json) | 用与线上完全相同的特征函数训练/导出；开发集拟合、盲测集只评一次；给出 Top-1/3/5、95% 置信区间、McNemar、一致性与“物理漏掉而图网络命中”的诊断数字 |
| `code/leak_agent.py` | [`disposal.py`](disposal.py)、[`disposal_tools.py`](disposal_tools.py)；真实 `.inp` 参考实现保留在 [`tools/leak_agent_wntr.py`](tools/leak_agent_wntr.py) | 工具层换成演示管网自己的稳态求解器（网页不依赖 WNTR）；同一套 MaaS 工具调用循环 + 离线模板；网页可一键生成处置单并展开工具调用轨迹 |

## 盲测结果（1,296 张测量单，8 个优化测点）

| 方法 | Top-1 | Top-3 | Top-5 |
|---|---:|---:|---:|
| 物理指纹（原主方案） | 53.94% | **77.24%** | 85.42% |
| 图神经网络（原对照） | 50.31% | 74.92% | 83.26% |
| 倒数排名融合（RRF） | 53.01% | 77.01% | 83.87% |
| 学习式融合（本版主方案） | 53.94% | 77.08% | 84.49% |
| 开源检索基线 LeakAgent-2（管段适配） | 22.76% | 47.76% | — |

- 融合 Top-3 的 95% 置信区间 74.85%–79.32%；对物理指纹 McNemar：融合补回 26 张、丢掉 28 张，p=0.89。
- 物理 Top-3 没命中而图网络命中的有 **42 张**（3.24%）；融合补回其中 26 张，理论上限 80.48%。
- **一致性是最有用的信号**：两法首选一致的 888 张单，融合 Top-3 85.81%；首选不一致的 408 张，只有 58.09%。页面据此给出“高/中/低”一致性，并在分歧时提示多查一个点。
- 开发集（47/57/72/88 m × 3/9/18/29 L/s、噪声种子 901–904，共 1,728 张）内按工况分组 5 折交叉验证：物理 82.75%，最好的学习式融合 82.47%，最好的非学习规则 82.70%。所以本版不宣称融合超过物理。
- 训练/盲测的水头、漏损档位和噪声种子均不重叠；盲测集只评一次。融合分是排序分，不是校准概率。

原始数字：[`results/fusion_report.json`](results/fusion_report.json)；每张单名次：[`results/fusion_per_sheet.csv`](results/fusion_per_sheet.csv)；开发集规则对比：[`results/fusion_dev_selection.json`](results/fusion_dev_selection.json)。

## 处置 Agent：大模型不编数字

`POST /api/dispatch` 接收和盲诊相同的 `source_head` + `deltas`（可选 `start`，默认 `B`），返回融合 Top-3 和处置单。三个工具都跑本地水力仿真：

1. `isolation_plan(pipe)`：要关哪些阀、停水段是哪些管段、正常输水流量。**阀门为模拟布置**：演示管网没有真实阀门台账，假设每段两端各一座隔离阀。
2. `closure_impact(pipes)`：关闭后重算稳态压力，返回影响用水节点数、低于 20 m 服务压力节点、最低压力、供水满足率、加权缺水。
3. `inspection_route(candidates, start)`：枚举候选管段的检查端与顺序，给出管长最短巡检路线；不是行车里程。

MaaS 模式下，大模型先调用工具、再按四部分写处置单（研判 / 巡检路线 / 关阀与停水影响 / 学员复盘要点）；所有数字只能来自工具返回。API Key 缺失、SDK 缺失、超时、配额或工具参数错误都会自动回退到同一套工具的离线模板，并在页面标出“已兜底”。

真实 `.inp` 管网的参考实现（需要 `wntr==1.5.0`，网页演示不依赖）：

```sh
python -m pip install wntr==1.5.0 six
python -m tools.leak_agent_wntr --inp examples/Net3.inp --candidates 123,125,129 --start River
```

它用 WNTR 自动生成阀门层做关阀分段，Net3 上跑出的示例：候选 123 需关 5 个阀、停水段 4 个节点、84 个节点压力不足；这是参考路径，不是本演示管网的数据。

## 可选云存储（RDS for MySQL / Redis）

这一层是**可选的代码能力，默认关闭**：没有配置环境变量时完全跳过，不导入 `pymysql` / `redis`，本地演示的接口、返回结构和页面行为都不变。**当前没有开通任何真实 RDS / Redis 实例，也没有做真实云联调**；`tests/test_storage.py` 只用伪造连接覆盖逻辑，不能据此写成“RDS / Redis 已接入”或“已真实云验证”。

- 只有 `/api/diagnose` 使用 Redis 缓存诊断结果；`/api/dispatch` 与 `/api/agent` 的 dispatch 只写 RDS 记录，不读写缓存，也不缓存大模型回答。
- RDS 保存盲诊记录（`agx_diagnosis_records`）和处置记录（`agx_disposal_records`），只写 `source_head`、`deltas` 和计算结果，**不写 `fault` / `leak_lps` 真值**。
- RDS / Redis 任一不可用、依赖未安装或连接失败时只记脱敏 warning，不阻断接口、不改变原返回。

**可选依赖**（仅在启用云存储时安装，普通演示不需要）：

```sh
python -m pip install -r requirements-cloud.txt
```

**环境变量**（连接信息全部从环境变量读取，示例为占位符，不写真实密码）：

| 环境变量 | 必填条件 | 默认值 | 用途 |
|---|---|---|---|
| `AGX_RDS_HOST` | 启用 RDS 时必填 | 空 | RDS 主机 |
| `AGX_RDS_PORT` | 否 | `3306` | RDS 端口 |
| `AGX_RDS_USER` | 启用 RDS 时必填 | 空 | 数据库用户 |
| `AGX_RDS_PASSWORD` | 启用 RDS 时必填 | 空 | 数据库密码 |
| `AGX_RDS_DATABASE` | 启用 RDS 时必填 | 空 | 数据库名 |
| `AGX_RDS_CONNECT_TIMEOUT` | 否 | `3` | 连接超时秒数 |
| `AGX_REDIS_HOST` | 启用 Redis 时必填 | 空 | Redis 主机 |
| `AGX_REDIS_PORT` | 否 | `6379` | Redis 端口 |
| `AGX_REDIS_DB` | 否 | `0` | Redis 逻辑库 |
| `AGX_REDIS_PASSWORD` | 按实例认证要求 | 空 | Redis 密码 |
| `AGX_REDIS_TIMEOUT` | 否 | `3` | 连接及操作超时秒数 |
| `AGX_REDIS_TTL_SECONDS` | 否 | `3600` | 诊断缓存 TTL |

**手工建表**：表结构在 `storage_schema.sql`，请求路径不会执行 DDL，需用有建表权限的账号执行一次：

```sh
mysql -h <rds-host> -P 3306 -u <db-user> -p <db-name> < storage_schema.sql
```

**配置与降级规则**：

- RDS 主机、用户、密码、数据库任一缺失时，RDS 整体禁用；未设置 `AGX_REDIS_HOST` 时 Redis 完全跳过。
- 缓存版本取 `models/fusion.json` 的 `version`；缓存结果版本不一致或 JSON 损坏时删除缓存并重新诊断。
- 未配置、依赖缺失、连接/认证/超时失败、表不存在或 SQL 失败，都只记 warning，接口照常返回原结果。
- 同步写入可能增加最多至超时时间的延迟，但不改变成功响应和状态码。

**验证方式**：`python -m pytest -q` 会运行 `tests/test_storage.py`，用伪造连接覆盖未配置 no-op、缓存命中/失效、真值隔离和失败降级，**不依赖真实 RDS / Redis**。

## 复现融合与测试

模型文件已随包提供，**普通运行和网页演示不需要 scikit-learn、PyTorch、WNTR 或云账号**。

```sh
python -m pip install -r requirements.txt
python -m pytest -q
```

重训融合（需要 scikit-learn；只重训融合不必装 torch）：

```sh
python -m pip install scikit-learn
python -m tools.export_fusion        # 约 1 分钟：导出盲测 1,296 + 开发 1,728 张单的候选打分
python -m tools.fusion_dev_select    # 开发集内选规则，不接触盲测集
python -m tools.fusion_eval          # 开发集拟合 → 盲测集单次评估，写 models/fusion.json
```

- `tools/export_fusion.py` 复刻 `tools/evaluate.py` 的随机数消耗顺序，导出后物理 Top-3 必须仍是 77.24%，否则会提示不一致。
- `tools/fusion_eval.py` 默认读取 `data/fusion/blind|dev`，输出 `results/fusion_report.json`、`results/fusion_per_sheet.csv`、`results/fusion_probe.json` 和 `models/fusion.json`。`fusion_probe.json` 是 12 张单的在线/离线名次校验样本，`tests/test_fusion.py` 会逐张比对。
- `python -m tools.evaluate` 仍是原来的三方法基准，输出 `models/benchmark.json`；重建指纹库/重训图网络的步骤见下方旧说明。

### 重建指纹库和图网络（可选）

```sh
python -m pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt -r requirements-training.txt
python -m tools.build_library             # 生成 945 条 EPANET 压差向量
python -m tools.train_graph               # CPU，导出 NumPy 权重并校对推理
python -m tools.evaluate
```

### 代码地图

| 文件 | 作用 |
|---|---|
| `topology.py` | 14 个用水节点、1 个水源、27 条管段的虚构管网 |
| `hydraulics.py` | 原型稳态求解器与出题；`run_experiment` 把融合结果一起返回 |
| `diagnosis.py` | 测点布设、物理指纹、图网络、开源基线；`score_sheet` 输出两种方法的原始分，`diagnose` 追加融合 |
| `fusion.py` | 融合特征（与离线训练共用）、逻辑回归打分、一致性判断、模型加载 |
| `models/fusion.json` | 部署用融合系数 + 盲测指标 + 训练工况 |
| `disposal_tools.py` | 演示管网上的三个 Agent 工具 |
| `disposal.py` | MaaS 工具调用循环、离线模板、Key-free 状态 |
| `tools/leak_agent_wntr.py` | 真实 `.inp` 管网的 WNTR 参考 Agent（可选） |
| `data/fusion/` | 导出的盲测/开发集原始打分，可重训 |
| `results/` | 融合报告、每单名次、在线校验样本、截图 |
| `llm.py` | 华为云 MaaS 配置（ai_config.json / 环境变量），两个 Agent 共用 |
| `agent.py` | AI 调度助手：simulate / node_status / compare_plans / localize 四个工具；处置单模式转给 `disposal.py` |
| `static/blind.*` | 盲诊实验台：融合主方案 + 三种独立意见 + 揭晓 |
| `static/index.html` `static/app.js` `static/style.css` | 总览：参数、关键指标、方案对比、融合定位、AI 调度助手 |
| `static/net3d.js` `static/vendor/` | 三维城市管网（three.js r170，本地打包，离线可用） |

### API 变化

- `POST /api/diagnose`：返回 `candidates`、`graph_ranking`、`centroid_ranking`，新增 `fusion`（完整 27 条融合名次、Top-3、一致性、模型协议）。仍然只接收 `source_head` 和 `deltas`，多传 `fault`/`leak_lps` 会被 422 拒绝。
- `POST /api/dispatch`：`{source_head, deltas, start?}`，返回 `fusion`、`physics_candidates`、`agent`（`engine`、`report`、`tool_trace`、`mode`、`maas`、可选 `fallback_reason`）。
- `GET /api/agent/status`：`configured`、`sdk`、`model`、`base_url`、`mode`、`note`；不返回 Key。
- `GET /api/benchmark`：原基准报告 + `fusion`（协议、训练工况、盲测指标）。
- `POST /api/agent`：`{question, mode: ask|dispatch, scenario}`，AI 调度助手；返回 `engine`、`model`、`answer`、`trace`（每次工具调用）、`preview`（可投到管网图上的推演）、可选 `fallback_reason`。
- `GET /api/assistant/status`：调度助手当前引擎（`llm` 或 `offline`），不返回 Key。
- `GET /health`：`{status, version, mode, fusion, agent}`。

## 哪些是现成的，哪些是项目做的？

| 环节 | 采用方式 |
|---|---|
| 生成训练数据 | 直接调用 USEPA/WNTR 的 EPANET 2.2 引擎。不是复写 EPANET，也不是实测数据。 |
| 现成算法基线 | 直接调用 LeakAgent-2 的 `GraphRAGTool.rank_partitions`；只映射测点、候选和训练指纹，不搬用原数据或成绩。 |
| 本项目的增量 | 让测点布局独立于事故真值；用压力指纹同时估计未知强度和候选管段；与本地训练的图网络、开源基线盲比；学习式融合与一致性置信度；MaaS 处置 Agent 与离线兜底；网页可揭晓并复放误判。 |
| 沿用原型 | 原在线稳态水力求解器、管网、页面和情景对比。保留两种不同求解器便于检验：训练查 EPANET，测试用原型产生读数。 |

**第三方组件**：EPANET 2.2 / WNTR（离线生成指纹，许可证见 `third_party/WNTR-LICENSE.md`）、LeakAgent-2（开源基线，`third_party/leakagent2/LICENSE`）、three.js（MIT，`static/vendor/THREE_LICENSE.txt`）。

## 适用边界

- 固定拓扑、单点漏损、已知正常压力参考、标量水头和合成高斯噪声。图网络按这张网的标签训练，不能直接换一座城市。
- 系统不是“有没有漏”的报警器；处置单是排查建议，不自动关阀。阀门为模拟布置，14 m 压力不足阈值和 20 m 服务压力是演示假设，真实工程必须换成阀门台账与服务压力标准。
- 融合没有显著超过物理指纹；不要把它说成“更准”，只能说“提供一致性置信度，并让大模型把候选变成可执行处置单”。
- MaaS 链路已用 deepseek-v4.1-flash-1017 完成真实联调（ask 调用 localize，dispatch 调用 7 次工具），无 Key 或调用失败时自动回退离线模板。已部署到华为云 ECS（cn-north-4），公网地址 http://120.46.177.229:8801/ ；RDS/Redis 实例未开通，这些云资源不能写进已完成的成果。

## 开源协议

本项目采用 **MIT License**，版权归 AquaGuard X Team 所有，完整文本见根目录 `LICENSE`。

第三方组件仍遵循各自许可证：EPANET 2.2 / WNTR、LeakAgent-2、three.js 等，详见 `third_party/` 与 `static/vendor/` 下的许可文件。
