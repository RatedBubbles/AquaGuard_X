from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from diagnosis import benchmark_report, diagnose
import agent
from disposal import dispatch, maas_status
from disposal_tools import DEFAULT_START, DemoTools, tool_payload
from fusion import model_card
from hydraulics import run_experiment, sample_scenario
from topology import NODES, PIPES

ROOT = Path(__file__).parent
app = FastAPI(title='AquaGuard X · 断流', version='0.9.0')
app.mount('/static', StaticFiles(directory=ROOT/'static'), name='static')


class Scenario(BaseModel):
    fault: str = 'P12'
    leak_lps: float = Field(default=11., ge=1, le=30)
    source_head: float = Field(default=54., ge=45, le=90)
    sensor_count: int = Field(default=8, ge=4, le=11)
    seed: int = Field(default=17, ge=0, le=100000)


class Readings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_head: float = Field(ge=45, le=90)
    deltas: dict[str, FiniteFloat] = Field(min_length=4, max_length=11)


class DispatchRequest(Readings):
    start: str = DEFAULT_START


@app.get('/', response_class=HTMLResponse)
def home():
    return (ROOT/'static'/'index.html').read_text(encoding='utf-8')


@app.get('/api/config')
def config():
    return {'nodes': NODES, 'pipes': PIPES, 'defaults': Scenario().model_dump()}


@app.post('/api/analyze')
def analyze(s: Scenario):
    try:
        return run_experiment(**s.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post('/api/sample', response_model=Readings)
def sample(s: Scenario):
    try:
        _, _, deltas = sample_scenario(**s.model_dump())
        return Readings(source_head=s.source_head, deltas=deltas)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post('/api/diagnose')
def blind_diagnosis(s: Readings):
    from storage import storage

    result = storage.get_diagnosis(s.source_head, s.deltas)
    if result is None:
        try:
            result = diagnose(s.source_head, s.deltas)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        storage.set_diagnosis(s.source_head, s.deltas, result)
    fusion = result.get('fusion') or {}
    agreement = fusion.get('agreement') or {}
    storage.save_diagnosis(s.source_head, s.deltas, (fusion.get('candidates') or [])[:3],
                           agreement.get('level'))
    return result


@app.post('/api/dispatch')
def disposal_plan(s: DispatchRequest):
    """One-click disposal sheet: fusion Top-3 → MaaS tools → offline fallback."""
    from storage import storage

    if s.start not in {n['id'] for n in NODES}:
        raise HTTPException(400, '未知巡检出发点')
    try:
        result = diagnose(s.source_head, s.deltas)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    tools = DemoTools(source_head=s.source_head)
    payload = tool_payload(result, s.start)
    agent = dispatch(tools, payload, s.start)
    fusion = result.get('fusion') or {}
    agreement = fusion.get('agreement') or {}
    maas = agent.get('mode') == 'maas'
    model = (agent.get('maas') or {}).get('model') if maas else None
    storage.save_disposal('api_dispatch', s.source_head, s.deltas,
                          (fusion.get('candidates') or [])[:3], agreement.get('level'), s.start,
                          agent.get('engine'), model, agent.get('report'),
                          agent.get('tool_trace') or [], agent.get('fallback_reason'))
    return {'fusion': result.get('fusion'), 'physics_candidates': result['candidates'][:3],
            'agent': agent}


@app.get('/api/agent/status')
def agent_status():
    return maas_status()


class AgentQuery(BaseModel):
    question: str = Field(default='', max_length=400)
    mode: str = Field(default='ask', pattern='^(ask|dispatch)$')
    scenario: Scenario = Scenario()


@app.post('/api/agent')
def assistant(q: AgentQuery):
    """AI 调度助手：自由提问或一键处置单；数字全部来自水力求解器与融合诊断。"""
    try:
        return agent.ask(q.question, q.scenario.model_dump(), q.mode)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # 不把堆栈暴露给页面
        raise HTTPException(500, f'调度助手出错：{type(e).__name__}') from e


@app.get('/api/assistant/status')
def assistant_status():
    return agent.status()


@app.get('/api/benchmark')
def benchmark():
    report = dict(benchmark_report())
    report['fusion'] = model_card()
    return report


@app.get('/health')
def health():
    return {'status': 'ok', 'version': app.version, 'mode': 'synthetic-demo',
            'fusion': model_card() is not None, 'agent': maas_status()['mode']}


if __name__ == '__main__':
    import uvicorn
    import os
    uvicorn.run(app, host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', 8801)))
