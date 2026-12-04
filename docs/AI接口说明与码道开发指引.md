# AquaGuard X · 大模型接口说明与码道开发指引

更新：2026-11-27（v0.9）

## 一、当前状态（请如实对外表述）

| 项目 | 状态 |
| --- | --- |
| 大模型接口代码（华为云 MaaS，OpenAI 兼容 + 函数调用） | 已完成；处置 Agent 和 AI 调度助手两条链路已用 deepseek-v4.1-flash-1017 完成真实 MaaS 联调，调用协议与兜底均验证 |
| 真实大模型联调 | 已完成：deepseek-v4.1-flash-1017，ask + dispatch 均真实调用成功 |
| 当前运行引擎 | 有 Key 时走 MaaS；无 Key/失败时回退离线规则 |
| 华为云 ECS 部署 | 已完成：cn-north-4 单机 ECS，公网 http://120.46.177.229:8801/ ，/health 返回 200；MaaS Key 通过环境变量注入 |
| RDS / Redis 云存储 | 可选代码能力已实现（默认关闭）；**未开通实例、未真实联调**，本地测试只用伪造连接 |
| 码道（CodeArts）开发与留证 | 已完成 4 个提交；证据见 `码道证据/` 文件夹 |

材料里可写“已接入华为云大模型”：2026-12-03 已用 deepseek-v4.1-flash-1017 完成真实联调（ask 1 次 localize；dispatch 7 次工具；fallback_reason 为空），无 Key 或调用失败时自动回退离线模板。

可选云存储指 `storage.py` 提供的 RDS for MySQL / Redis 记录与缓存能力：未配置环境变量时完全跳过，不导入 `pymysql` / `redis`，不影响现有接口与页面。**代码能力不等于已经接入云资源**；在真正开通实例并完成联调前，材料里不要写“RDS / Redis 已接入”或“已真实云验证”。可选依赖安装、环境变量、手工执行建表脚本和降级行为见 README 的“可选云存储（RDS for MySQL / Redis）”一节。

## 二、两个 Agent，一份配置

```
                         ┌── 总览页「AI 调度助手」提问 ──► POST /api/agent (mode=ask)
用户                      │        agent.py：simulate / node_status / compare_plans / localize
                         │
                         ├── 「生成抢修处置单」────────► POST /api/agent (mode=dispatch)
                         │                               或 POST /api/dispatch
                         │        disposal.py：融合 Top-3 → isolation_plan / closure_impact / inspection_route
                         │
                         └── 两者共用 llm.py：读取 ai_config.json 或环境变量
                                   有 Key → 华为云 MaaS 大模型做函数调用
                                   无 Key / 调用失败 → 离线规则模板（同一套工具）
```

设计原则：**大模型只负责理解、调度和表达，不负责计算。** 压力、流量、供水率由稳态水力求解器算出，漏点名次由“物理指纹 × 图神经网络”的学习式融合给出。界面会列出每次工具调用，评委可逐条核对。

## 三、配置

文件：项目根目录 `ai_config.json`（模板 `ai_config.example.json`；该文件已写进 `.gitignore`）

| 字段 | 说明 |
| --- | --- |
| `base_url` | `https://api.modelarts-maas.com/openai/v1`（MaaS OpenAI 兼容地址，仅“西南-贵阳一”） |
| `model` | 控制台里的模型名，必须支持函数调用；默认 `glm-5.2`，以控制台为准 |
| `api_key` | MaaS 控制台创建的 API Key；**留空 = 离线模式** |
| `timeout` | 单次请求超时（秒），默认 40 |

环境变量优先级高于文件：`MAAS_API_KEY`、`MAAS_BASE_URL`、`MAAS_MODEL`（旧名 `AGX_LLM_*` 仍兼容）。部署到 ECS 时建议用环境变量或 `.env`，不把 Key 写进任何会提交的文件。

## 四、接口

| 接口 | 作用 |
| --- | --- |
| `POST /api/agent` | 调度助手。`{question, mode: "ask"|"dispatch", scenario:{fault, leak_lps, source_head, sensor_count, seed}}`，返回 `engine`、`model`、`answer`、`trace`、`preview`、可选 `fallback_reason` |
| `GET /api/assistant/status` | 调度助手引擎：`llm` 或 `offline`，不返回 Key |
| `POST /api/dispatch` | 处置 Agent 原接口：`{source_head, deltas, start?}`，只收测点压差，返回融合结果与处置单 |
| `GET /api/agent/status` | 处置 Agent 状态：`configured`、`sdk`、`model`、`mode`，不返回 Key |
| `GET /health` | `{status, version, mode, fusion, agent}` |

处置单模式下，系统先按当前场景生成一张测量单，再交给融合诊断；诊断过程拿不到真实漏点。

## 五、工具

| Agent | 工具 | 返回要点 |
| --- | --- | --- |
| 调度助手 | `simulate(closed, boost)` | 供水满足率、医院学校加权供水、漏损、重点设施压力、压力不足节点、目标分值 |
| 调度助手 | `node_status(node, closed?, boost?)` | 压力、正常时压力、压力变化、供水比例 |
| 调度助手 | `compare_plans()` | 四种内置方案对比，含推荐标记 |
| 调度助手 | `localize(k)` | 融合 Top-k，每条附物理指纹名次、图网络名次；两法一致性与补查建议 |
| 处置 Agent | `isolation_plan(pipe)` | 需关模拟隔离阀、停水分段、正常输水流量 |
| 处置 Agent | `closure_impact(pipes)` | 影响用水节点数、低于 20 m 节点数、最低压力、供水满足率 |
| 处置 Agent | `inspection_route(candidates, start)` | 最短巡检顺序、检查端、总管线距离 |

## 六、拿到 Key 后的验证步骤（已完成）

1. ✅ 填好 `ai_config.json`（或设置 `MAAS_API_KEY`），重启服务。
2. ✅ 打开 `/api/agent/status`，`mode` 应为 `maas`；页面右上角显示“AI：华为云 ModelArts Studio（MaaS）”。
3. ✅ 点调度助手的 4 个快捷问题和“生成抢修处置单”：回答下方应显示模型名而不是“离线规则模板”，“调用了 N 次工具”里有记录，回答里的数字与轨迹一致。
4. ✅ 故意填错 Key，确认页面提示“大模型调用失败，已自动切换”，仍能出结果。
5. ✅ 录屏、截图留证。

2026-12-03 实测：ask 1 次 localize；dispatch 7 次工具；fallback_reason 为空。

## 七、码道（CodeArts）开发记录

赛题要求用码道开发并留证。已在码道里完成下面这些真实改动，每一步保留对话截图和提交记录：

1. **需求理解**：让码道通读 README、`app.py`、`diagnosis.py`、`fusion.py`、`disposal.py`、`agent.py`，复述模块与数据流。
2. **云存储层**：已通过码道生成 `storage.py`，提供可选的 RDS for MySQL（存处置单、盲诊记录）和 Redis（缓存诊断结果）能力，没配置时自动跳过；目前属于“代码能力已实现”，**尚未开通真实实例和联调**。
3. **问题修复**：运行 `python -m pytest -q`，把失败贴回码道修复。
4. **真实联调**：拿到 Key 后，让码道排查模型名、工具调用格式等报错。

## 八、可写进申报书的一段话（按实际情况修改）

> 平台采用“机理计算 + 混合智能诊断 + 大模型调度”的架构：稳态水力求解器负责压力、流量与供水率计算，物理指纹与图神经网络经学习式融合给出漏点排序和一致性置信度；华为云 ModelArts Studio（MaaS）大模型通过函数调用理解调度员的自然语言问题，自主调用水力推演、方案对比、融合定位、关阀分段、停水影响、巡检路线等工具，生成抢修处置单。回答中的所有数值均来自工具返回，界面同步展示调用轨迹；大模型不可用时自动切换离线模板，保障应急场景可用。
