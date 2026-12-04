"""AquaGuard X · AI 调度助手

两个引擎共用同一套“工具”（全部调用本项目的水力求解器与融合诊断，数字只来自工具）：
  1. 华为云 MaaS 大模型（OpenAI 兼容接口，函数调用）——在 ai_config.json 或环境变量里填 Key 后启用；
  2. 离线规则引擎——未配置大模型、或大模型调用失败时自动接管，保证演示不中断。

两种模式：
  ask      自由提问（“关掉 P07 医院还能保供吗”），调用 simulate / node_status / compare_plans / localize；
  dispatch 生成抢修处置单，交给 disposal.py 的处置 Agent：融合 Top-3 → 关阀分段 / 停水影响 / 巡检路线。

大模型只负责：理解问题、决定调用哪些工具、把工具结果组织成调度语言。
任何压力、流量、供水率数字都必须来自工具返回值，系统提示词中明确禁止编造。
"""
from __future__ import annotations

import json
import re
import urllib.request

import disposal
from disposal_tools import DEFAULT_START, DemoTools, tool_payload
from hydraulics import NODES, PIPES, PM, solve, run_experiment, sample_scenario
from diagnosis import diagnose
from llm import load_config

NM = {n['id']: n for n in NODES}
NAME2ID = {n['name']: n['id'] for n in NODES}
PRIORITY = [n['id'] for n in NODES if n['type'] in ('hospital', 'school')]
SERVICE_PRESSURE = 20.0   # 压力相关用水模型中满足全部需水的压力（m），与 hydraulics.solve 一致

# ------------------------------------------------------------------ 配置

def status() -> dict:
    cfg = load_config()
    on = bool(cfg['api_key'])
    return {'engine': 'llm' if on else 'offline', 'provider': cfg['provider'] if on else '离线规则引擎',
            'model': cfg['model'] if on else None, 'base_url': cfg['base_url'] if on else None}

# ------------------------------------------------------------------ 工具层（只调用求解器）

def _brief(res: dict) -> dict:
    nodes = res['nodes']
    low = sorted([n for n in nodes if n['pressure'] < SERVICE_PRESSURE or not n['connected']], key=lambda n: n['pressure'])
    return {
        '供水满足率_%': res['service_pct'],
        '医院学校加权供水_%': res['weighted_service_pct'],
        '漏损_Ls': round(res['leak_lps'], 2),
        '缺水量_Ls': round(res['unmet_lps'], 2),
        '重点设施': [{'节点': NM[i]['name'], '压力_m': n['pressure'], '供水比例_%': n['ratio']} for i in PRIORITY for n in nodes if n['id'] == i],
        '压力不足节点': [{'节点': NM[n['id']]['name'], '压力_m': n['pressure'], '供水比例_%': n['ratio']} for n in low[:6]],
    }


def _public_summary(result: dict) -> dict:
    """给大模型看的工具结果：去掉真实漏损/缺水量，避免泄露盲诊真值。"""
    if not isinstance(result, dict):
        return result
    clean = dict(result)
    clean.pop('漏损_Ls', None)
    clean.pop('缺水量_Ls', None)
    rows = clean.get('方案对比')
    if isinstance(rows, list):
        clean['方案对比'] = [
            {k: v for k, v in row.items() if k not in ('漏损_Ls', '缺水量_Ls')}
            for row in rows
        ]
    return clean


def _cost(res: dict, closed: list, boost: float) -> float:
    """与 run_experiment 相同的公开评分函数。"""
    return round(res['weighted_unmet'] + 2.2 * res['leak_lps'] + 4.0 * len(closed) + 0.7 * boost, 2)


def tool_simulate(sc: dict, closed: list | None = None, boost: float = 0) -> dict:
    closed = [p for p in (closed or []) if p in PM]
    boost = max(0.0, min(20.0, float(boost or 0)))
    res = solve(fault=sc['fault'], leak_lps=sc['leak_lps'], source_head=sc['source_head'] + boost, closed=closed)
    out = _brief(res)
    out.update({'关闭管段': closed, '水厂增压_m': boost, '目标分值': _cost(res, closed, boost)})
    return {'summary': out, 'raw': res, 'closed': closed, 'boost': boost}


def tool_node(sc: dict, node: str, closed: list | None = None, boost: float = 0) -> dict:
    nid = node if node in NM else NAME2ID.get(node)
    if not nid:
        return {'summary': {'错误': f'没有名为 {node} 的节点'}}
    healthy = solve(fault=sc['fault'], leak_lps=0, source_head=sc['source_head'], scenario_leak=False)
    res = solve(fault=sc['fault'], leak_lps=sc['leak_lps'], source_head=sc['source_head'] + float(boost or 0), closed=[p for p in (closed or []) if p in PM])
    if nid == 'SRC':
        return {'summary': {'节点': NM[nid]['name'], '出厂水头_m': sc['source_head'] + float(boost or 0)}}
    h = next(n for n in healthy['nodes'] if n['id'] == nid)
    n = next(n for n in res['nodes'] if n['id'] == nid)
    return {'summary': {'节点': NM[nid]['name'], '压力_m': n['pressure'], '正常时压力_m': h['pressure'],
                        '压力变化_m': round(n['pressure'] - h['pressure'], 2), '实际供水_Ls': n['delivered'],
                        '需水_Ls': n['demand'], '供水比例_%': n['ratio'], '是否连通': n['connected']}}


def _experiment(sc: dict) -> dict:
    return run_experiment(fault=sc['fault'], leak_lps=sc['leak_lps'], source_head=sc['source_head'],
                          sensor_count=sc.get('sensor_count', 8), seed=sc.get('seed', 17))


def tool_compare(sc: dict, exp: dict | None = None) -> dict:
    exp = exp or _experiment(sc)
    rows = [{'方案': o['name'], '关闭管段': o['closed'], '水厂增压_m': o['boost'], '供水满足率_%': o['result']['service_pct'],
             '医院学校加权供水_%': o['result']['weighted_service_pct'], '漏损_Ls': round(o['result']['leak_lps'], 2), '目标分值': o['cost'],
             '推荐': o['id'] == exp['recommended']} for o in exp['options']]
    return {'summary': {'方案对比': rows, '评分说明': '目标分值=加权缺水+2.2×漏损+4×关阀数+0.7×增压米数，越低越好'}, 'exp': exp}


def tool_localize(sc: dict, exp: dict | None = None, k: int = 3) -> dict:
    exp = exp or _experiment(sc)
    fu = exp.get('fusion') or {}
    ag = fu.get('agreement', {})
    top = [{'管段': c['pipe'], '位置': f"{NM[PM[c['pipe']]['a']]['name']}—{NM[PM[c['pipe']]['b']]['name']}",
            '融合分': c['fused_score'], '物理指纹名次': c['physics_rank'], '图网络名次': c['graph_rank']}
           for c in fu.get('candidates', [])[:k]]
    return {'summary': {'最可能漏点': top, '两法一致性': ag.get('label'), '提示': ag.get('hint'), '建议补查': ag.get('extra_check'),
                        '监测点': exp['sensors'],
                        '说明': '物理指纹与图神经网络各自独立排序，再由学习式融合给出名次；融合分只用于排序，不是概率'}, 'exp': exp}


TOOLS_SPEC = [
    {'type': 'function', 'function': {'name': 'simulate', 'description': '在当前故障场景下，按指定的关阀管段和水厂增压做一次水力推演，返回供水满足率、重点设施（医院/学校）与压力不足节点',
        'parameters': {'type': 'object', 'properties': {'closed': {'type': 'array', 'items': {'type': 'string'}, 'description': '要关闭的管段编号，如 ["P12","P07"]'},
                                                        'boost': {'type': 'number', 'description': '水厂额外增压米数，0~20'}}}}},
    {'type': 'function', 'function': {'name': 'node_status', 'description': '查询某个节点在指定处置下的压力、正常时压力与供水情况',
        'parameters': {'type': 'object', 'properties': {'node': {'type': 'string', 'description': '节点编号或名称，如 E 或 第一人民医院'},
                                                        'closed': {'type': 'array', 'items': {'type': 'string'}}, 'boost': {'type': 'number'}}, 'required': ['node']}}},
    {'type': 'function', 'function': {'name': 'compare_plans', 'description': '对比系统内置的四种处置方案（不处置/精确隔离/扩大隔离/隔离+增压）', 'parameters': {'type': 'object', 'properties': {}}}},
    {'type': 'function', 'function': {'name': 'localize', 'description': '给出最可能的漏点管段：物理指纹 × 图神经网络的学习式融合 Top-k，以及两种方法是否一致', 'parameters': {'type': 'object', 'properties': {'k': {'type': 'integer'}}}}},
]


class Session:
    """一次提问内的工具调用与轨迹记录。"""
    def __init__(self, sc: dict):
        self.sc, self.trace, self.preview, self._exp = sc, [], None, None

    def exp(self):
        if self._exp is None:
            self._exp = _experiment(self.sc)
        return self._exp

    def call(self, name: str, args: dict) -> dict:
        if name == 'simulate':
            r = tool_simulate(self.sc, args.get('closed'), args.get('boost', 0))
            self.preview = {'closed': r['closed'], 'boost': r['boost'], 'result': r['raw'], 'cost': r['summary']['目标分值']}
        elif name == 'node_status':
            r = tool_node(self.sc, args.get('node', ''), args.get('closed'), args.get('boost', 0))
        elif name == 'compare_plans':
            r = tool_compare(self.sc, self.exp())
        elif name == 'localize':
            r = tool_localize(self.sc, self.exp(), int(args.get('k') or 3))
        else:
            r = {'summary': {'错误': f'未知工具 {name}'}}
        self.trace.append({'tool': name, 'args': args, 'result': r['summary']})
        return r['summary']

# ------------------------------------------------------------------ 大模型引擎

SYSTEM = """你是城市供水管网的应急调度助手，服务于 AquaGuard X 推演平台。
规则：
1. 涉及压力、流量、供水率、漏损的任何数字，必须先调用工具获得，只能引用工具返回值，严禁估算或编造。
2. 用户问“如果关掉某管段/增压多少”，调用 simulate；问某个小区/医院，调用 node_status；问怎么处置，先 compare_plans 再视需要 simulate；问漏点在哪，调用 localize。
3. 回答用中文，先给结论，再列 2~4 条关键数字，最后一句提示风险或下一步。不超过 180 字。
4. 本平台是教学级稳态模型的合成场景，不得表述为真实工程结论。
5. 当前是盲诊场景：你不知道真实故障管段和真实漏损量，不能假设或引用未提供的真值；需要定位时必须调用 localize。"""

def _post(cfg: dict, body: dict) -> dict:
    req = urllib.request.Request(cfg['base_url'].rstrip('/') + '/chat/completions', data=json.dumps(body).encode('utf-8'),
                                 headers={'Content-Type': 'application/json', 'Authorization': f"Bearer {cfg['api_key']}"})
    with urllib.request.urlopen(req, timeout=cfg['timeout']) as r:
        return json.loads(r.read().decode('utf-8'))


def run_llm(cfg: dict, ses: Session, prompt: str) -> str:
    ctx = (
        f"当前场景：合成管网，出厂水头 {ses.sc['source_head']} m，"
        f"{ses.sc.get('sensor_count', 8)} 个压力测点。"
        "真实漏点和漏损量未知；涉及定位时必须先调用 localize，"
        "不得假设或引用未提供的真值。"
    )
    msgs = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': ctx + '\n' + prompt}]
    for _ in range(6):
        data = _post(cfg, {'model': cfg['model'], 'messages': msgs, 'tools': TOOLS_SPEC, 'temperature': 0.2})
        msg = data['choices'][0]['message']
        calls = msg.get('tool_calls') or []
        if not calls:
            return (msg.get('content') or '').strip()
        msgs.append({'role': 'assistant', 'content': msg.get('content') or '', 'tool_calls': calls})
        for c in calls:
            try:
                args = json.loads(c['function'].get('arguments') or '{}')
            except json.JSONDecodeError:
                args = {}
            result = ses.call(c['function']['name'], args)
            msgs.append({'role': 'tool', 'tool_call_id': c['id'],
                         'content': json.dumps(_public_summary(result), ensure_ascii=False)})
    raise RuntimeError('大模型超过最大工具调用轮数')

# ------------------------------------------------------------------ 离线规则引擎

def _parse(q: str) -> dict:
    pipes = []
    for d in re.findall(r'[Pp]\s*(\d{1,2})', q):
        pid = f'P{int(d):02d}'
        if pid in PM and pid not in pipes:
            pipes.append(pid)
    nodes = [nid for name, nid in NAME2ID.items() if name in q]
    if re.search(r'医院', q) and not nodes: nodes = [i for i in PRIORITY if NM[i]['type'] == 'hospital']
    if re.search(r'学校|中学', q) and not nodes: nodes = [i for i in PRIORITY if NM[i]['type'] == 'school']
    m = re.search(r'(增压|加压|提升|提高|抬高)[^\d]{0,6}(\d+(?:\.\d+)?)', q) or re.search(r'(\d+(?:\.\d+)?)\s*(?:米|m)\s*(?:的)?(?:增压|扬程)', q)
    boost = float(m.group(m.lastindex)) if m else (5.0 if re.search(r'增压|加压', q) else 0.0)
    return {'pipes': pipes, 'nodes': nodes, 'boost': boost,
            'close': bool(re.search(r'关|隔离|切断|停', q)), 'dispatch': bool(re.search(r'处置单|工单|处置方案|怎么办|怎么处置|建议', q)),
            'where': bool(re.search(r'哪|定位|漏点|可疑|排查|巡检', q)), 'compare': bool(re.search(r'对比|比较|哪个方案|四种|最好', q))}


def _fmt_sim(s: dict) -> list:
    lines = [f"供水满足率 {s['供水满足率_%']}%，医院学校加权供水 {s['医院学校加权供水_%']}%，漏损 {s['漏损_Ls']} L/s。"]
    for f in s['重点设施']:
        lines.append(f"{f['节点']}：压力 {f['压力_m']} m，供水 {f['供水比例_%']}%{'（不足）' if f['供水比例_%'] < 99.5 else ''}。")
    if s['压力不足节点']:
        lines.append('压力不足：' + '、'.join(f"{n['节点']} {n['压力_m']} m" for n in s['压力不足节点'][:4]) + '。')
    return lines


def run_dispatch(sc: dict, client=None) -> dict:
    """处置单：按当前场景生成测量单 → 融合诊断 → 处置 Agent（MaaS 优先，离线兜底）。

    诊断只拿到水厂水头和测点压差，不知道真实漏点。"""
    _, _, deltas = sample_scenario(sc['fault'], sc['leak_lps'], sc['source_head'], sc.get('sensor_count', 8), sc.get('seed', 17))
    result = diagnose(sc['source_head'], deltas)
    tools = DemoTools(source_head=sc['source_head'])
    out = disposal.dispatch(tools, tool_payload(result, DEFAULT_START), DEFAULT_START, client=client)
    trace = [{'tool': t['tool'], 'args': t['args'], 'result': t['result']} for t in out.get('tool_trace', [])]
    # 三维视图预览：按处置单的最可疑管段做一次关阀推演
    preview = None
    top = (result.get('fusion') or {}).get('candidates', [{}])[0].get('pipe')
    if top:
        plan = next((t['result'] for t in trace if t['tool'] == 'isolation_plan' and t['args'].get('pipe') == top), {})
        closed = [p for p in (plan.get('停水分段管段') or [top]) if p in PM]
        r = tool_simulate(sc, closed, 0)
        preview = {'closed': r['closed'], 'boost': 0, 'result': r['raw'], 'cost': r['summary']['目标分值']}
    maas = out.get('mode') == 'maas'
    model = out['maas']['model'] if maas else None
    from storage import storage
    fusion = result.get('fusion') or {}
    storage.save_disposal('agent_dispatch', sc['source_head'], deltas,
                          (fusion.get('candidates') or [])[:3],
                          (fusion.get('agreement') or {}).get('level'), DEFAULT_START,
                          out.get('engine', ''), model, out.get('report', ''), trace,
                          out.get('fallback_reason'))
    return {'engine': out.get('engine', ''), 'model': model,
            'fallback_reason': out.get('fallback_reason'), 'answer': out.get('report', ''),
            'trace': trace, 'preview_raw': preview, 'source': 'disposal'}


def run_offline(ses: Session, q: str, mode: str) -> str:
    t = _parse(q)
    if t['pipes'] and t['close'] or t['boost']:
        closed = t['pipes'] if t['close'] else []
        s = ses.call('simulate', {'closed': closed, 'boost': t['boost']})
        base = ses.call('simulate', {'closed': [], 'boost': 0})
        ses.preview = {'closed': s['关闭管段'], 'boost': s['水厂增压_m'], 'result': solve(fault=ses.sc['fault'], leak_lps=ses.sc['leak_lps'], source_head=ses.sc['source_head'] + s['水厂增压_m'], closed=s['关闭管段']), 'cost': s['目标分值']}
        what = '、'.join(closed) and f"关闭 {'、'.join(closed)}" or ''
        what += (('，' if what else '') + f"水厂增压 {t['boost']:g} m") if t['boost'] else ''
        stop = s['漏损_Ls'] < 0.05
        short = [f['节点'] for f in s['重点设施'] if f['供水比例_%'] < 99.5]
        guard = '医院、学校全部保供' if not short else f"{'、'.join(short)}供水不足"
        out = [f"推演结论：{what}，{'可以止漏' if stop else '不能止漏'}，{guard}。"] + _fmt_sim(s)
        out.append(f"对比不处置：供水满足率 {base['供水满足率_%']}% → {s['供水满足率_%']}%，漏损 {base['漏损_Ls']} → {s['漏损_Ls']} L/s；目标分值 {s['目标分值']}。")
        for nid in [x for x in t['nodes'] if x not in PRIORITY][:2]:
            n = ses.call('node_status', {'node': nid, 'closed': closed, 'boost': t['boost']})
            out.append(f"{n['节点']}：压力 {n['压力_m']} m（正常时 {n['正常时压力_m']} m），供水 {n['供水比例_%']}%。")
        return '\n'.join(out)
    if t['nodes']:
        out = []
        for nid in t['nodes'][:3]:
            n = ses.call('node_status', {'node': nid})
            if '错误' in n: continue
            if '出厂水头_m' in n: out.append(f"{n['节点']}：出厂水头 {n['出厂水头_m']} m。"); continue
            state = '正常' if n['供水比例_%'] >= 99.5 else '供水不足'
            out.append(f"{n['节点']}（不处置时）：压力 {n['压力_m']} m，比正常时{'降低' if n['压力变化_m'] < 0 else '升高'} {abs(n['压力变化_m'])} m，供水 {n['供水比例_%']}%，{state}。")
        return '\n'.join(out) or '没有识别到节点。'
    if t['where']:
        loc = ses.call('localize', {'k': 3})
        return ('最可能的漏点（物理指纹 × 图神经网络学习式融合）：\n'
                + '\n'.join(f"{i + 1}. {c['管段']} {c['位置']}，融合分 {c['融合分']}（物理第 {c['物理指纹名次']}、图网络第 {c['图网络名次']}）" for i, c in enumerate(loc['最可能漏点']))
                + f"\n两法一致性：{loc['两法一致性']}。{loc['提示'] or ''}")
    if t['compare']:
        rows = ses.call('compare_plans', {})['方案对比']
        return '四种方案（目标分值越低越好）：\n' + '\n'.join(f"{'★ ' if r['推荐'] else '· '}{r['方案']}：供水 {r['供水满足率_%']}%，漏损 {r['漏损_Ls']} L/s，分值 {r['目标分值']}" for r in rows)
    s = ses.call('simulate', {'closed': [], 'boost': 0})
    ses.preview = None
    return '\n'.join(['当前（不处置）状态：'] + _fmt_sim(s) + ['可以这样问我：“关掉 P07 医院还能保供吗”“增压 5 米效果如何”“漏点可能在哪”“生成处置单”。'])

# ------------------------------------------------------------------ 入口

def ask(question: str, scenario: dict, mode: str = 'ask') -> dict:
    sc = {'fault': scenario.get('fault', 'P12'), 'leak_lps': float(scenario.get('leak_lps', 11)),
          'source_head': float(scenario.get('source_head', 54)), 'sensor_count': int(scenario.get('sensor_count', 8)),
          'seed': int(scenario.get('seed', 17))}
    if sc['fault'] not in PM:
        raise ValueError('未知管段')
    q = (question or '').strip()[:400]
    if mode == 'dispatch' or (re.search(r'处置单|工单|处置方案|怎么处置|怎么办', q) and not re.search(r'[Pp]\s*\d', q)):
        out = run_dispatch(sc)
        return _finish(out, out.pop('preview_raw'))
    cfg = load_config()
    ses = Session(sc)
    engine, model, reason = '离线规则引擎', None, None
    if cfg['api_key']:
        try:
            answer = run_llm(cfg, ses, q)
            engine, model = cfg['provider'], cfg['model']
        except Exception as e:                     # 网络、鉴权、配额、模型异常 → 自动兜底
            reason = f'{type(e).__name__}: {str(e)[:160]}'
            ses = Session(sc)
            answer = run_offline(ses, q, mode)
    else:
        answer = run_offline(ses, q, mode)
    return _finish({'engine': engine, 'model': model, 'fallback_reason': reason, 'answer': answer, 'trace': ses.trace}, ses.preview)


def _finish(out: dict, p: dict | None) -> dict:
    prev = None
    if p:
        label = ('关闭 ' + '、'.join(p['closed']) if p['closed'] else '') + (('，' if p['closed'] else '') + f"增压 {p['boost']:g} m" if p['boost'] else '')
        prev = {'id': 'agent', 'name': f"助手推演：{label or '不处置'}", 'closed': p['closed'], 'boost': p['boost'],
                'action': '由 AI 调度助手调用水力求解器生成', 'result': p['result'], 'cost': p['cost']}
    out['preview'] = prev
    return out
