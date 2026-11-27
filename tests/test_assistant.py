"""AI 调度助手：离线规则引擎 + 大模型协议（用本地模拟服务验证，不需要真实 Key）"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import agent

SC = {'fault': 'P12', 'leak_lps': 11, 'source_head': 54}


def test_offline_what_if_uses_solver_numbers():
    r = agent.ask('关掉P07，医院还能保供吗', SC)
    assert r['engine'] == '离线规则引擎'
    assert [t['tool'] for t in r['trace']][0] == 'simulate'
    assert r['preview']['closed'] == ['P07']
    sim = r['trace'][0]['result']
    assert f"{sim['供水满足率_%']}%" in r['answer']          # 回答里的数字来自求解器


def test_offline_boost_and_close_together():
    r = agent.ask('关闭p12再增压3米', SC)
    assert r['preview']['closed'] == ['P12'] and r['preview']['boost'] == 3
    assert r['preview']['result']['leak_lps'] == 0


def test_offline_localize_and_compare_and_dispatch():
    assert agent.ask('漏点可能在哪', SC)['trace'][0]['tool'] == 'localize'
    assert agent.ask('四种方案对比', SC)['trace'][0]['tool'] == 'compare_plans'
    d = agent.ask('', SC, 'dispatch')
    for k in ('一、研判结论', '二、巡检路线', '三、关阀与停水影响', '四、给巡检学员的复盘要点'):
        assert k in d['answer']
    tools = {t['tool'] for t in d['trace']}
    assert tools == {'isolation_plan', 'closure_impact', 'inspection_route'}
    assert d['preview'] and d['preview']['closed']          # 三维视图可预览关阀


def test_localize_uses_fusion():
    s = agent.ask('漏点可能在哪', SC)['trace'][0]['result']
    assert {'融合分', '物理指纹名次', '图网络名次'} <= set(s['最可能漏点'][0]) and s['两法一致性']


def test_status_offline_without_key(monkeypatch):
    monkeypatch.setattr(agent, 'load_config', lambda: {'api_key': '', 'provider': 'x', 'model': 'm', 'base_url': 'u', 'timeout': 5})
    assert agent.status()['engine'] == 'offline'


class _Mock(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        msgs = body['messages']
        if msgs[-1]['role'] != 'tool':
            msg = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'c1', 'type': 'function', 'function': {'name': 'simulate', 'arguments': '{"closed":["P12"],"boost":5}'}}]}
        else:
            msg = {'role': 'assistant', 'content': '模拟大模型回答：' + json.loads(msgs[-1]['content'])['供水满足率_%'].__str__()}
        out = json.dumps({'choices': [{'message': msg}]}).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(out)

    def log_message(self, *a):
        pass


def test_llm_tool_calling_protocol(monkeypatch):
    srv = HTTPServer(('127.0.0.1', 0), _Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = {'api_key': 'k', 'provider': '华为云 MaaS', 'model': 'mock', 'base_url': f'http://127.0.0.1:{srv.server_port}', 'timeout': 5}
    monkeypatch.setattr(agent, 'load_config', lambda: cfg)
    r = agent.ask('关闭P12增压5米', SC)
    srv.shutdown()
    assert r['engine'] == '华为云 MaaS' and r['fallback_reason'] is None
    assert r['trace'][0]['tool'] == 'simulate' and r['answer'].startswith('模拟大模型回答')


def test_llm_failure_falls_back(monkeypatch):
    monkeypatch.setattr(agent, 'load_config', lambda: {'api_key': 'k', 'provider': 'x', 'model': 'm', 'base_url': 'http://127.0.0.1:9', 'timeout': 2})
    r = agent.ask('漏点可能在哪', SC)
    assert r['engine'] == '离线规则引擎' and r['fallback_reason']
