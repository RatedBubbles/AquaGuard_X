import pytest
from fastapi.testclient import TestClient
from app import app
from diagnosis import benchmark_report, library
from topology import PIPE_IDS

client = TestClient(app)


def test_no_truth_in_diagnosis_or_layout():
    scenario = dict(fault='P02', leak_lps=3, source_head=60, seed=4, sensor_count=7)
    sheet = client.post('/api/sample',json=scenario).json()
    assert set(sheet) == {'source_head','deltas'}
    other = client.post('/api/sample',json=scenario | dict(fault='P20', leak_lps=28)).json()
    assert sheet['deltas'].keys() == other['deltas'].keys()
    result = client.post('/api/diagnose',json=sheet).json()
    assert set(result['graph_ranking']) == set(result['centroid_ranking']) == set(PIPE_IDS)
    assert {v['pipe'] for v in result['candidates']} == set(PIPE_IDS)
    sim = client.post('/api/analyze',json=scenario).json()
    assert result['candidates'][:8] == sim['candidates']
    assert result['graph_ranking'][:8] == sim['graph_ranking']
    for key, value in [('fault','P01'),('leak_lps',3)]:
        assert client.post('/api/diagnose',json=sheet | {key:value}).status_code == 422


@pytest.mark.parametrize('deltas',[{'A':1}, {'A':0,'B':0,'C':0,'X':0}])
def test_invalid_sensor_sheet(deltas):
    assert client.post('/api/diagnose',json={'source_head':54,'deltas':deltas}).status_code in (400,422)


def test_replay_and_holdout_protocol():
    report = benchmark_report(); heads, levels, _ = library()
    assert set(heads).isdisjoint(report['test_heads'])
    assert set(levels).isdisjoint(report['test_nominal_lps'])
    case = report['first_all_outside_top3']
    out = client.post('/api/diagnose',json={k:case[k] for k in ('source_head','deltas')}).json()
    for key, seq in [('physics',[r['pipe'] for r in out['candidates']]),('graph',out['graph_ranking']),('centroid',out['centroid_ranking'])]:
        assert seq.index(case['fault']) + 1 == case['ranks'][key] > 3
        assert report['budgets']['8']['optimized'][key]['n'] == len(report['noise_seeds'])*report['independent_hydraulic_cases']
