"""Hydraulic tool layer for the disposal Agent — demo network, no WNTR.

The web demo intentionally runs on the same steady-state prototype solver as
the rest of the app, so the Agent's numbers are reproducible without a WNTR
installation. The three tools mirror the repair package's ``leak_agent.py``:

1. ``isolation_plan``  — valves to close and the segment they isolate;
2. ``closure_impact``  — pressure-driven checks after closing those pipes;
3. ``inspection_route``— shortest pipe-length route through the candidates.

Valves are **simulated**: this fictional network has no valve ledger, so the
documented assumption is one isolation valve at each end of every pipe.
"""
from __future__ import annotations

from itertools import permutations, product

import networkx as nx

from hydraulics import solve
from topology import NODES, PIPES, PM

DEFAULT_START = 'B'          # 维修班组驻地：西区枢纽（演示假设）
MIN_PRESSURE_M = 14.0        # 占位阈值，真实项目应换成服务压力标准


class DemoTools:
    def __init__(self, source_head: float = 54.0, min_pressure: float = MIN_PRESSURE_M):
        self.source_head = float(source_head)
        self.min_pressure = float(min_pressure)
        self.graph = nx.Graph()
        for p in PIPES:
            self.graph.add_edge(p['a'], p['b'], weight=float(p['length']))
        self.node_ids = {n['id'] for n in NODES}

    # ---------------------------------------------------------------- 1) 关阀
    def isolation_plan(self, pipe: str) -> dict:
        p = PM.get(pipe)
        if p is None:
            return {'错误': f'未知管段 {pipe}'}
        before = solve(fault=pipe, leak_lps=0, source_head=self.source_head, scenario_leak=False)
        return {
            '管段': pipe,
            '连接': f"{p['a']}→{p['b']}",
            '需关闭阀门': [f"{pipe}·{p['a']}侧", f"{pipe}·{p['b']}侧"],
            '停水分段管段': [pipe],
            '分段内用水节点': [],
            '相邻节点': [p['a'], p['b']],
            '正常输水流量_Lps': round(float(before['pipe_flows'].get(pipe, 0.0)), 2),
            '说明': '演示假设：每段两端各设一座模拟隔离阀，无真实阀门台账。',
        }

    # ------------------------------------------------------------ 2) 停水影响
    def closure_impact(self, pipes, min_pressure: float | None = None) -> dict:
        threshold = self.min_pressure if min_pressure is None else float(min_pressure)
        service_m = 20.0  # 压力相关需水模型的服务压力门槛（与 hydraulics.solve 一致）
        closed = [p for p in pipes if p in PM]
        if not closed:
            return {'错误': '没有可关闭的有效管段'}
        res = solve(fault='P12', leak_lps=0, source_head=self.source_head,
                    closed=closed, scenario_leak=False)
        low, low_service, unserved = [], [], []
        for n in res['nodes']:
            item = {'节点': n['id'], '压力_m': n['pressure']}
            if not n['connected'] or n['ratio'] <= 0:
                unserved.append(item)
            if n['pressure'] < threshold:
                low.append(item)
            if n['pressure'] < service_m or n['ratio'] < 99.9:
                low_service.append({**item, '供水满足率': n['ratio'] / 100.0})
        low.sort(key=lambda x: x['压力_m'])
        pressures = [n['pressure'] for n in res['nodes']]
        affected = {x['节点'] for x in low_service} | {x['节点'] for x in unserved}
        return {
            '关闭管段': closed,
            '压力阈值_m': threshold,
            '服务压力阈值_m': service_m,
            '影响用水节点数': len(affected),
            '低于服务压力节点数': len(low_service),
            '压力不足节点': low[:10],
            '低于服务压力节点': sorted(low_service, key=lambda x: x['压力_m'])[:10],
            '断供节点': unserved,
            '最低压力_m': round(min(pressures), 2) if pressures else None,
            '全网供水满足率': round(res['service_pct'] / 100.0, 4),
            '加权供水满足率': round(res['weighted_service_pct'] / 100.0, 4),
            '加权缺水流量_Lps': res['weighted_unmet'],
            '仿真残差_Lps': res['balance_error'],
        }

    # ------------------------------------------------------------ 3) 巡检路线
    def inspection_route(self, candidates, start: str = DEFAULT_START) -> dict:
        if start not in self.node_ids:
            return {'错误': f'未知出发点 {start}'}
        cands = [c for c in candidates if c in PM]
        invalid = [c for c in candidates if c not in PM]
        if not cands:
            return {'错误': '没有可巡检的有效管段'}
        if len(cands) > 6:
            # 枚举端点与全排列，超过 6 个候选会爆炸；网页只传 Top-3。
            return {'错误': '一次最多规划 6 个候选点'}
        endpoints = [(PM[c]['a'], PM[c]['b']) for c in cands]

        def dist(a, b):
            return nx.shortest_path_length(self.graph, a, b, weight='weight')

        best = None
        for chosen in product(*endpoints):
            for order in permutations(range(len(cands))):
                seq = [start] + [chosen[i] for i in order]
                try:
                    total = sum(dist(a, b) for a, b in zip(seq, seq[1:]))
                except nx.NetworkXNoPath:
                    continue
                if best is None or total < best['total']:
                    best = dict(total=total, seq=seq,
                                stops=[{'管段': cands[i], '检查端': chosen[i]} for i in order])
        route = {'出发点': start, '巡检顺序': best['stops'], '节点路径': best['seq'],
                 '总管线距离_m': round(best['total'], 1),
                 '说明': '巡检点取候选管段的一端；枚举端点组合与顺序取管长最短路径，不是行车里程。'}
        if invalid:
            route['忽略的候选'] = invalid
        return route


def tool_payload(diagnosis: dict, start: str = DEFAULT_START) -> dict:
    """Structured context handed to the LLM: Top-3 fusion candidates + agreement."""
    fused = diagnosis.get('fusion') or {}
    candidates = fused.get('candidates', [])[:3]
    agreement = fused.get('agreement', {})
    leak = (diagnosis.get('candidates') or [{}])[0].get('estimated_nominal_lps')
    return {
        '融合候选': [dict(管段=c['pipe'], 融合分=c['fused_score'],
                       物理名次=c['physics_rank'], 图网络名次=c['graph_rank'],
                       两法Top3一致=c['agree_top3']) for c in candidates],
        '方法一致性': {'等级': agreement.get('label'),
                     '首选一致': agreement.get('top1_same'),
                     '前三条重叠': agreement.get('top3_overlap', []),
                     '补查候选': agreement.get('extra_check'),
                     '提示': agreement.get('hint')},
        '物理法估计漏损_Lps': leak,
        '巡检出发点': start,
        '说明': '融合分只用于排序，不是校准概率；诊断过程不接收真实漏点。',
    }
