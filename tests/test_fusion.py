import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from fusion import FEATS, build_features, fuse, load_model
from topology import PIPE_IDS

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent


def fixed_sheet():
    res = client.post('/api/sample', json=dict(fault='P12', leak_lps=11, source_head=54,
                                               sensor_count=8, seed=17))
    assert res.status_code == 200
    return res.json()


def test_model_metadata_matches_report():
    model = load_model()
    assert model is not None
    assert tuple(model['features']) == tuple(FEATS)
    blind = model['blind']
    assert blind['n_sheets'] == 1296
    assert blind['physics']['top3'] == pytest.approx(0.7724, abs=1e-3)
    assert blind['fusion']['top3'] == pytest.approx(0.7708, abs=1e-3)
    assert blind['agreement']['top1_same']['n'] + blind['agreement']['top1_differs']['n'] == 1296


def test_features_are_within_sheet():
    phys = {p: float(len(PIPE_IDS) - i) for i, p in enumerate(PIPE_IDS)}
    gnn = {p: float(i) for i, p in enumerate(PIPE_IDS)}
    rows = build_features(phys, gnn, PIPE_IDS)
    assert [r['pipe'] for r in rows] == list(PIPE_IDS)
    assert rows[0]['phys_rank'] == 1 and rows[0]['gnn_rank'] == len(PIPE_IDS)
    assert rows[0]['phys_gap'] == 0.0
    assert all(0.0 <= r['phys_rr'] <= 1.0 for r in rows)


def test_agreement_levels():
    high = {p: (100.0 if p == 'P01' else 1.0) for p in PIPE_IDS}
    same = dict(high)
    assert fuse(high, same, PIPE_IDS)['agreement']['level'] == 'high'

    g1 = {p: (100.0 if p == 'P01' else 1.0) for p in PIPE_IDS}
    g2 = {p: (100.0 if p == 'P02' else 1.0) for p in PIPE_IDS}
    assert fuse(g1, g2, PIPE_IDS)['agreement']['level'] == 'medium'

    top_a = {p: (100.0 - i if p in ('P01','P02','P03') else 1.0) for i, p in enumerate(PIPE_IDS)}
    top_b = {p: (100.0 - i if p in ('P04','P05','P06') else 1.0) for i, p in enumerate(PIPE_IDS)}
    assert fuse(top_a, top_b, PIPE_IDS)['agreement']['level'] == 'low'


def test_diagnosis_returns_fused_ranking():
    out = client.post('/api/diagnose', json=fixed_sheet()).json()
    fused = out['fusion']
    assert fused is not None
    assert set(fused['ranking']) == set(PIPE_IDS)
    assert fused['candidates'][0]['pipe'] == fused['ranking'][0]
    assert fused['agreement']['level'] in ('high', 'medium', 'low')
    assert fused['model']['protocol']


def test_online_matches_offline_probe():
    probe_path = ROOT / 'results/fusion_probe.json'
    if not probe_path.exists():
        pytest.skip('缺少 results/fusion_probe.json')
    probe = json.loads(probe_path.read_text(encoding='utf-8'))
    for case in probe:
        out = client.post('/api/diagnose', json={'source_head': case['source_head'],
                                                 'deltas': case['deltas']}).json()
        assert out['fusion']['ranking'][:3] == case['fused_top3'], case['sheet_id']


def test_benchmark_exposes_fusion_card():
    card = client.get('/api/benchmark').json()['fusion']
    assert card['blind']['n_sheets'] == 1296
    assert card['trained_on']['sheets'] == 1728
    assert card['blind']['mcnemar_vs_physics']['p'] > 0.05
