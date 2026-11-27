import json

import pytest
from fastapi.testclient import TestClient

from app import app
from diagnosis import diagnose
from disposal import TOOL_SCHEMAS, dispatch, maas_status, run_maas, run_offline
from disposal_tools import DemoTools, tool_payload
from topology import PIPE_IDS

client = TestClient(app)


def sample_sheet():
    res = client.post('/api/sample', json=dict(fault='P12', leak_lps=11, source_head=54,
                                               sensor_count=8, seed=17))
    return res.json()


def sample_payload():
    sheet = sample_sheet()
    return tool_payload(diagnose(sheet['source_head'], sheet['deltas']), 'B'), sheet


def test_tools_compute_from_the_same_solver():
    tools = DemoTools(source_head=54)
    plan = tools.isolation_plan('P12')
    assert plan['需关闭阀门'] == ['P12·E侧', 'P12·H侧']
    assert plan['停水分段管段'] == ['P12']
    impact = tools.closure_impact(['P12'])
    assert impact['影响用水节点数'] >= impact['低于服务压力节点数']
    assert 0 <= impact['全网供水满足率'] <= 1
    route = tools.inspection_route(['P12', 'P26', 'P14'], 'B')
    assert {s['管段'] for s in route['巡检顺序']} == {'P12', 'P26', 'P14'}
    assert route['总管线距离_m'] > 0
    assert tools.isolation_plan('P99')['错误']
    assert tools.inspection_route(['P12'], 'X')['错误']
    assert tools.inspection_route(list(PIPE_IDS[:7]), 'B')['错误']


def test_offline_dispatch_has_four_sections_and_trace():
    payload, _ = sample_payload()
    out = run_offline(DemoTools(source_head=54), payload, 'B')
    assert out['mode'] == 'offline'
    for section in ('一、研判结论', '二、巡检路线', '三、关阀与停水影响', '四、给巡检学员的复盘要点'):
        assert section in out['report']
    tools = [item['tool'] for item in out['tool_trace']]
    assert tools.count('isolation_plan') == 3
    assert tools.count('closure_impact') == 3
    assert tools.count('inspection_route') == 1
    assert payload['融合候选'][0]['管段'] in out['report']


def test_dispatch_endpoint_offline(monkeypatch):
    monkeypatch.delenv('MAAS_API_KEY', raising=False)
    sheet = sample_sheet()
    res = client.post('/api/dispatch', json={**sheet, 'start': 'B'})
    assert res.status_code == 200
    body = res.json()
    assert body['agent']['mode'] == 'offline'
    assert body['agent']['maas']['configured'] is False
    assert '一、研判结论' in body['agent']['report']
    assert body['fusion']['ranking'][0] in body['agent']['report']


def test_dispatch_validation():
    sheet = sample_sheet()
    assert client.post('/api/dispatch', json={**sheet, 'fault': 'P12'}).status_code == 422
    assert client.post('/api/dispatch', json={**sheet, 'start': 'X'}).status_code == 400


def test_agent_status_never_leaks_key(monkeypatch):
    monkeypatch.setenv('MAAS_API_KEY', 'sk-should-not-appear')
    status = maas_status()
    assert status['configured'] is True
    assert 'sk-should-not-appear' not in json.dumps(status, ensure_ascii=False)


# ---------------------------------------------------------------- MaaS 模拟链路
class FakeFunction:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class FakeCall:
    def __init__(self, call_id, name, arguments):
        self.id = call_id
        self.function = FakeFunction(name, arguments)


class FakeMessage:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self, exclude_none=True):
        calls = [{'id': c.id, 'type': 'function',
                  'function': {'name': c.function.name, 'arguments': c.function.arguments}}
                 for c in (self.tool_calls or [])]
        return {'role': 'assistant', 'content': self.content, 'tool_calls': calls}


class FakeResponse:
    def __init__(self, message):
        self.choices = [type('Choice', (), {'message': message})()]


class FakeCompletions:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.script.pop(0)


class FakeClient:
    def __init__(self, script):
        self.chat = type('Chat', (), {'completions': FakeCompletions(script)})()


def test_maas_tool_loop_with_mock_client():
    payload, _ = sample_payload()
    client_stub = FakeClient([
        FakeResponse(FakeMessage(tool_calls=[FakeCall('c1', 'isolation_plan',
                                                      json.dumps({'pipe': 'P12'}))])),
        FakeResponse(FakeMessage(content='【研判】P12 最可疑。\n【路线】B→E。')),
    ])
    out = run_maas(DemoTools(source_head=54), payload, 'B', client=client_stub)
    assert out['mode'] == 'maas'
    assert out['tool_trace'][0]['tool'] == 'isolation_plan'
    assert out['tool_trace'][0]['result']['管段'] == 'P12'
    assert 'P12 最可疑' in out['report']
    assert len(client_stub.chat.completions.requests) == 2


def test_maas_unknown_tool_is_reported():
    payload, _ = sample_payload()
    client_stub = FakeClient([
        FakeResponse(FakeMessage(tool_calls=[FakeCall('c1', '__init__', '{}')])),
        FakeResponse(FakeMessage(content='继续用已知工具。')),
    ])
    out = run_maas(DemoTools(source_head=54), payload, 'B', client=client_stub)
    assert out['tool_trace'][0]['tool'] == '__init__'
    assert '未知工具' in out['tool_trace'][0]['result']['错误']
    assert out['report'] == '继续用已知工具。'


def test_dispatch_falls_back_when_llm_raises():
    payload, _ = sample_payload()

    class Broken:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    raise RuntimeError('quota exceeded')

    out = dispatch(DemoTools(source_head=54), payload, 'B', client=Broken())
    assert out['mode'] == 'offline'
    assert 'quota exceeded' in out['fallback_reason']
    assert '一、研判结论' in out['report']
