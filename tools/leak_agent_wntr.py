"""
AquaGuard_X · 漏损处置 Agent（华为云 ModelArts Studio / MaaS 驱动）

参考实现（来自修复包）：面向真实 .inp 管网，需要 wntr==1.5.0。
网页演示走的是 disposal.py + disposal_tools.py（同一套 MaaS 工具调用思路，
不依赖 wntr）；本文件用于接入真实管网或演示 WNTR 阀门分段。

把“算法给出 Top-3 可疑节点”升级成“AI 给出可执行的处置方案”：
  大模型（MaaS：DeepSeek-V3.2 / GLM）负责规划与解释，
  WNTR 工具负责算得准的部分（关阀分段、停水影响、巡检路线），
  大模型不可用时自动切换到离线模板（双引擎兜底，现场演示不翻车）。

环境变量：
  MAAS_API_KEY   ModelArts Studio 控制台创建的 API Key
  MAAS_BASE_URL  默认 https://api.modelarts-maas.com/openai/v1 （西南-贵阳一，OpenAI 兼容接口）
  MAAS_MODEL     默认 deepseek-v3.2

自测：python leak_agent.py --inp Net3.inp --candidates 123,125,129 --start River
"""
import argparse
import json
import os

import networkx as nx
import wntr

# ---------------------------------------------------------------- 工具层（全部可离线运行）


class NetworkTools:
    def __init__(self, inp_path, valves_per_node=2, seed=123):
        self.inp_path = inp_path
        self.wn = wntr.network.WaterNetworkModel(inp_path)
        self.G = self.wn.to_graph().to_undirected()
        # 真实项目请替换为管网台账里的阀门表（DataFrame: link, node）
        self.valves = wntr.network.generate_valve_layer(
            self.wn, placement_type="strategic", n=valves_per_node, seed=seed
        )
        self.node_seg, self.link_seg, self.seg_size = wntr.metrics.valve_segments(self.G, self.valves)

    # 1) 关阀方案：要修某个节点附近的管，需要关哪些阀、停掉哪一段
    def isolation_plan(self, node):
        node = str(node)
        if node not in self.node_seg.index:
            return {"error": f"节点 {node} 不存在"}
        seg = int(self.node_seg[node])
        seg_nodes = self.node_seg[self.node_seg == seg].index.tolist()
        seg_links = self.link_seg[self.link_seg == seg].index.tolist()
        # 边界阀：阀门两侧（所在管段 / 紧邻节点）一侧属于本分段、另一侧不属于
        valves = [
            f"{r.link}@{r.node}"
            for r in self.valves.itertuples()
            if (self.node_seg.get(r.node) == seg) != (self.link_seg.get(r.link) == seg)
        ]
        affected_demand = sum(
            self.wn.get_node(n).base_demand for n in seg_nodes if n in self.wn.junction_name_list
        )
        return {
            "节点": node,
            "所属阀门分段": seg,
            "需关闭阀门": valves,
            "分段内节点数": len(seg_nodes),
            "分段内管段": seg_links,
            "分段基础需水量_m3s": round(affected_demand, 5),
        }

    # 2) 停水影响：关掉这一段后，全网还有哪些节点压力不足（压力驱动仿真）
    def closure_impact(self, pipes, min_pressure=14.0, hours=24):
        wn = wntr.network.WaterNetworkModel(self.inp_path)
        wn.options.time.duration = hours * 3600
        wn.options.hydraulic.demand_model = "PDD"
        wn.options.hydraulic.required_pressure = 20.0
        wn.options.hydraulic.minimum_pressure = 0.0
        closed = []
        for p in pipes:
            if p in wn.pipe_name_list:
                wn.get_link(p).initial_status = wntr.network.LinkStatus.Closed
                closed.append(p)
        res = wntr.sim.WNTRSimulator(wn).run_sim()
        pres = res.node["pressure"][wn.junction_name_list]
        dem = res.node["demand"][wn.junction_name_list].clip(lower=0)
        expected = wntr.metrics.expected_demand(wn)[wn.junction_name_list]
        low = pres.min()[pres.min() < min_pressure]
        served = float(dem.sum().sum() / max(expected.sum().sum(), 1e-9))
        return {
            "关闭管段": closed,
            "压力不足节点数": int(len(low)),
            "压力不足节点_前10": low.sort_values().head(10).round(1).to_dict(),
            "全网供水满足率": round(served, 4),
            "压力阈值_m": min_pressure,
        }

    # 3) 巡检路线：从出发点出发，按管长最短顺序走完全部候选点（候选≤5 时直接枚举最优）
    def inspection_route(self, candidates, start):
        from itertools import permutations

        cands = [str(c) for c in candidates if str(c) in self.G]
        Gw = nx.Graph()
        for name, link in self.wn.links():
            u, v = link.start_node_name, link.end_node_name
            w = float(getattr(link, "length", 0.0) or 1.0)  # 泵、阀按 1 m 计
            if not Gw.has_edge(u, v) or Gw[u][v]["weight"] > w:
                Gw.add_edge(u, v, weight=w)
        dist = lambda a, b: nx.shortest_path_length(Gw, a, b, weight="weight")
        best = min(
            permutations(cands),
            key=lambda order: sum(dist(a, b) for a, b in zip((start,) + order, order)),
        )
        total = sum(dist(a, b) for a, b in zip((start,) + best, best))
        return {"出发点": start, "巡检顺序": list(best), "总管线距离_m": round(total, 1)}


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "isolation_plan",
            "description": "查询维修某个节点附近管段时需要关闭的阀门、停水分段范围和受影响需水量",
            "parameters": {"type": "object", "properties": {"node": {"type": "string"}}, "required": ["node"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "closure_impact",
            "description": "对关闭一组管段做 24 小时压力驱动水力仿真，返回压力不足节点数和全网供水满足率",
            "parameters": {
                "type": "object",
                "properties": {"pipes": {"type": "array", "items": {"type": "string"}}},
                "required": ["pipes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspection_route",
            "description": "规划从出发点依次巡检全部候选节点的最短管线路线",
            "parameters": {
                "type": "object",
                "properties": {
                    "candidates": {"type": "array", "items": {"type": "string"}},
                    "start": {"type": "string"},
                },
                "required": ["candidates", "start"],
            },
        },
    },
]

SYSTEM_PROMPT = """你是城市供水管网的漏损处置调度助手。
输入是诊断模型给出的可疑漏点 Top-3（含置信度与两种方法的一致性）。
你必须先调用工具拿到数据，再写方案；所有数字只能来自工具结果，不得编造。
输出四部分：1) 研判结论（哪个点最可疑、为什么）；2) 巡检路线；
3) 关阀与停水影响（对比各候选点的停水代价，给出先查哪个的理由）；4) 给巡检学员的复盘要点。"""


# ---------------------------------------------------------------- 大模型引擎（华为云 MaaS）


def run_llm_agent(tools, diagnosis, start, max_rounds=6):
    from openai import OpenAI

    client = OpenAI(
        api_key=os.environ["MAAS_API_KEY"],
        base_url=os.environ.get("MAAS_BASE_URL", "https://api.modelarts-maas.com/openai/v1"),
    )
    model = os.environ.get("MAAS_MODEL", "deepseek-v3.2")
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"诊断结果：{json.dumps(diagnosis, ensure_ascii=False)}；巡检出发点：{start}"},
    ]
    trace = []
    for _ in range(max_rounds):
        resp = client.chat.completions.create(model=model, messages=messages, tools=TOOL_SCHEMAS, temperature=0.2)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return {"engine": f"华为云 MaaS · {model}", "report": msg.content, "tool_trace": trace}
        messages.append(msg.model_dump(exclude_none=True))
        for call in msg.tool_calls:
            args = json.loads(call.function.arguments or "{}")
            result = getattr(tools, call.function.name)(**args)
            trace.append({"tool": call.function.name, "args": args, "result": result})
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(result, ensure_ascii=False)})
    raise RuntimeError("Agent 超过最大轮数")


# ---------------------------------------------------------------- 离线兜底引擎


def run_offline(tools, diagnosis, start):
    cands = [c["node"] for c in diagnosis["top3"]]
    route = tools.inspection_route(cands, start)
    plans = {c: tools.isolation_plan(c) for c in cands}
    impacts = {c: tools.closure_impact(plans[c].get("分段内管段", [])) for c in cands}
    lines = [f"【研判】最可疑节点 {cands[0]}（置信度 {diagnosis['top3'][0]['score']:.2f}）"]
    lines.append(f"【巡检路线】{start} → " + " → ".join(route["巡检顺序"]) + f"，约 {route['总管线距离_m']} m")
    for c in cands:
        p, i = plans[c], impacts[c]
        lines.append(f"【{c}】关阀 {len(p.get('需关闭阀门', []))} 个，停水分段 {p.get('分段内节点数')} 个节点，"
                     f"压力不足节点 {i['压力不足节点数']} 个，供水满足率 {i['全网供水满足率']:.1%}")
    return {"engine": "离线规则模板（大模型不可用时兜底）", "report": "\n".join(lines),
            "tool_trace": [route, plans, impacts]}


def dispatch(tools, diagnosis, start):
    if os.environ.get("MAAS_API_KEY"):
        try:
            return run_llm_agent(tools, diagnosis, start)
        except Exception as e:  # 网络、配额、模型异常 → 自动兜底
            out = run_offline(tools, diagnosis, start)
            out["fallback_reason"] = repr(e)[:200]
            return out
    return run_offline(tools, diagnosis, start)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--inp", required=True)
    ap.add_argument("--candidates", required=True, help="逗号分隔，按可疑程度排序")
    ap.add_argument("--start", required=True)
    a = ap.parse_args()
    tools = NetworkTools(a.inp)
    nodes = a.candidates.split(",")
    diagnosis = {"top3": [{"node": n, "score": s} for n, s in zip(nodes, (0.62, 0.21, 0.09))]}
    print(json.dumps(dispatch(tools, diagnosis, a.start), ensure_ascii=False, indent=2, default=str))
