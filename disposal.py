"""Disposal Agent: Huawei Cloud MaaS tool-calling with an offline fallback.

The LLM never invents hydraulic numbers. It plans, calls the three tools in
:mod:`disposal_tools` (valve isolation, closure impact, inspection route) and
writes the disposal sheet from the tool results. If ``MAAS_API_KEY`` is absent,
the SDK is missing or any call fails, the same tools are executed by a fixed
template so the live demo cannot get stuck.

Configuration comes from :mod:`llm` (ai_config.json or the environment
variables MAAS_API_KEY / MAAS_BASE_URL / MAAS_MODEL), shared with the
AI 调度助手 in :mod:`agent`.
"""
from __future__ import annotations

import importlib.util
import json
from disposal_tools import DEFAULT_START
from llm import BASE_URL_DEFAULT, MODEL_DEFAULT, load_config

TOOL_SCHEMAS = [
    {
        'type': 'function',
        'function': {
            'name': 'isolation_plan',
            'description': '查询维修某条管段时需要关闭的阀门、停水分段范围和正常输水流量',
            'parameters': {'type': 'object', 'properties': {'pipe': {'type': 'string'}},
                           'required': ['pipe']},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'closure_impact',
            'description': '对关闭一组管段做稳态压力仿真，返回影响用水节点数、最低压力和全网供水满足率',
            'parameters': {
                'type': 'object',
                'properties': {'pipes': {'type': 'array', 'items': {'type': 'string'}},
                               'min_pressure': {'type': 'number'}},
                'required': ['pipes'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'inspection_route',
            'description': '规划从出发点依次巡检全部候选管段的最短管线路线',
            'parameters': {
                'type': 'object',
                'properties': {'candidates': {'type': 'array', 'items': {'type': 'string'}},
                               'start': {'type': 'string'}},
                'required': ['candidates', 'start'],
            },
        },
    },
]

TOOL_NAMES = {schema['function']['name'] for schema in TOOL_SCHEMAS}

SYSTEM_PROMPT = """你是城市供水管网的漏损处置调度助手。
输入是融合诊断给出的可疑漏点 Top-3、两种方法的一致性、物理法估计漏损和巡检出发点。
你必须先调用工具拿到数据，再写处置单；所有数字只能来自工具返回，不得编造。
工具返回“错误”时如实说明，不要猜。不要声称已经真的关阀。
按下面四部分输出纯文本：
1) 研判结论：哪个点最可疑、为什么；两法一致或分歧如何影响可信度。
2) 巡检路线：从出发点依次到各候选点，给出管段、检查端和总管线距离。
3) 关阀与停水影响：对比各候选的需关阀门、影响用水节点数、供水满足率，说明先查哪个。
4) 给巡检学员的复盘要点：2-3 条，指出这次判断的薄弱环节。"""


def maas_status() -> dict:
    """Key-free status for the UI; never returns the key itself."""
    cfg = load_config()
    configured = bool(cfg['api_key'])
    sdk = importlib.util.find_spec('openai') is not None
    model, base_url = cfg['model'], cfg['base_url']
    if configured and sdk:
        mode, note = 'maas', f'华为云 MaaS 已配置 · {model}（{base_url}）'
    elif configured:
        mode, note = 'offline', '已配置 MaaS Key，但未安装 openai SDK，自动走离线模板'
    else:
        mode, note = 'offline', '未配置 MaaS Key：处置单由离线规则模板生成'
    return {'configured': configured, 'sdk': sdk, 'model': model,
            'base_url': base_url, 'mode': mode, 'note': note}


# ---------------------------------------------------------------- 离线兜底引擎
def _fmt_pct(x):
    return f'{100 * float(x):.1f}%' if x is not None else '—'


def run_offline(tools, diagnosis: dict, start: str = DEFAULT_START) -> dict:
    cands = [c['管段'] for c in diagnosis.get('融合候选', [])]
    if not cands:
        return {'engine': '离线规则模板', 'report': '没有可处置的候选管段。',
                'tool_trace': [], 'mode': 'offline'}
    route = tools.inspection_route(cands, start)
    plans = {c: tools.isolation_plan(c) for c in cands}
    impacts = {c: tools.closure_impact(plans[c].get('停水分段管段') or [c])
               for c in cands}

    top = diagnosis['融合候选'][0]
    agreement = diagnosis.get('方法一致性', {})
    lines = ['一、研判结论',
             f"最可疑管段 {top['管段']}：融合排序分 {top['融合分']:.3f}，"
             f"物理指纹第 {top['物理名次']} 名、图神经网络第 {top['图网络名次']} 名。",
             f"方法一致性：{agreement.get('等级', '未知')}。{agreement.get('提示', '')}",
             f"物理法估计标称漏损约 {diagnosis.get('物理法估计漏损_Lps')} L/s"
             "（仅用于判断量级，不是本次处置的决策值）。",
             '',
             '二、巡检路线',
             f"从 {route.get('出发点', start)} 出发：" +
             ' → '.join(f"{s['检查端']}（查 {s['管段']}）" for s in route.get('巡检顺序', [])),
             f"管线最短距离合计 {route.get('总管线距离_m')} m；这是按管长计算，不是行车里程。",
             '']

    lines.append('三、关阀与停水影响')
    for c in cands:
        plan, impact = plans[c], impacts[c]
        if '错误' in plan or '错误' in impact:
            lines.append(f'- {c}：工具返回错误（{plan.get("错误") or impact.get("错误")}），需要人工复核。')
            continue
        lines.append(
            f"- {c}（{plan.get('连接')}）：关 {len(plan.get('需关闭阀门', []))} 个模拟隔离阀，"
            f"停水段仅 {plan.get('管段')}；正常输水 {plan.get('正常输水流量_Lps')} L/s。"
            f"关闭后影响 {impact.get('影响用水节点数')} 个用水节点"
            f"（其中低于 20 m 服务压力 {impact.get('低于服务压力节点数')} 个），"
            f"最低压力 {impact.get('最低压力_m')} m，全网供水满足率 "
            f"{_fmt_pct(impact.get('全网供水满足率'))}。")
    order = sorted(cands, key=lambda c: (impacts[c].get('影响用水节点数', 999)
                                         if '错误' not in impacts[c] else 999))
    lines.append(f"建议先查 {top['管段']}（可疑度最高）；若现场线索不符，再按停水代价从小到大检查："
                 + ' → '.join(order) + '。')
    lines += ['', '四、给巡检学员的复盘要点',
              f"1. 两种方法首选{'一致' if agreement.get('首选一致') else '不一致'}，"
              + ('一致时可信度较高，可以按融合顺序直接查。' if agreement.get('首选一致')
                 else f"分歧时要多查一个点：建议补查 {agreement.get('补查候选') or '另一方法首选'}。"),
              '2. 小漏损时压差接近 0.22 m 的噪声水平，候选名次容易翻转；处置单给的是排查顺序，不是报警。',
              '3. 单里的每个数字都来自本地水力仿真；阀门为模拟布置，真实工程需替换为阀门台账和服务压力标准。']
    return {'engine': '离线规则模板（大模型不可用时的兜底）', 'report': '\n'.join(lines),
            'tool_trace': ([{'tool': 'inspection_route',
                             'args': {'candidates': cands, 'start': start},
                             'result': route}]
                           + [{'tool': 'isolation_plan', 'args': {'pipe': c}, 'result': plans[c]}
                              for c in cands]
                           + [{'tool': 'closure_impact',
                               'args': {'pipes': plans[c].get('停水分段管段') or [c]},
                               'result': impacts[c]} for c in cands]),
            'mode': 'offline'}


# ---------------------------------------------------------------- 华为云 MaaS 引擎
def run_maas(tools, diagnosis: dict, start: str = DEFAULT_START, client=None) -> dict:
    from openai import OpenAI

    cfg = load_config()
    if client is None:
        if not cfg['api_key']:
            raise RuntimeError('未配置 MaaS API Key')
        client = OpenAI(api_key=cfg['api_key'], base_url=cfg['base_url'] or BASE_URL_DEFAULT,
                        timeout=60.0)
    model = cfg['model'] or MODEL_DEFAULT
    messages = [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': json.dumps(
            {'诊断': diagnosis, '巡检出发点': start}, ensure_ascii=False)},
    ]
    trace = []
    for _ in range(6):
        resp = client.chat.completions.create(model=model, messages=messages,
                                              tools=TOOL_SCHEMAS, temperature=0.2)
        msg = resp.choices[0].message
        calls = getattr(msg, 'tool_calls', None)
        if not calls:
            return {'engine': f'华为云 MaaS · {model}', 'report': msg.content or '',
                    'tool_trace': trace, 'mode': 'maas'}
        messages.append(msg.model_dump(exclude_none=True))
        for call in calls:
            name = call.function.name
            args = {}
            if name not in TOOL_NAMES:
                result = {'错误': f'未知工具 {name}'}
            else:
                try:
                    args = json.loads(call.function.arguments or '{}')
                    result = getattr(tools, name)(**args)
                except Exception as exc:  # 工具参数错误不应拖垮整条链路
                    result = {'错误': f'{type(exc).__name__}: {exc}'[:200]}
            trace.append({'tool': name, 'args': args, 'result': result})
            messages.append({'role': 'tool', 'tool_call_id': call.id,
                             'content': json.dumps(result, ensure_ascii=False, default=str)})
    raise RuntimeError('Agent 超过最大轮数')


def dispatch(tools, diagnosis: dict, start: str = DEFAULT_START, client=None) -> dict:
    """MaaS first, offline template as the guaranteed fallback."""
    status = maas_status()
    if client is None and not (status['configured'] and status['sdk']):
        out = run_offline(tools, diagnosis, start)
    else:
        try:
            out = run_maas(tools, diagnosis, start, client=client)
        except Exception as exc:
            out = run_offline(tools, diagnosis, start)
            out['fallback_reason'] = f'{type(exc).__name__}: {exc}'[:300]
    out['maas'] = status
    return out
