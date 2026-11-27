"""Learned fusion of the physics-fingerprint and graph rankers.

The two upstream rankers stay untouched. A small logistic model (fitted offline
by ``tools.fusion_eval``) combines their per-sheet normalised scores, ranks and
"confidence gaps". Feature construction lives here and is imported by both the
offline trainer and the online diagnosis, so training and serving cannot drift.

Runtime dependency: NumPy only. ``models/fusion.json`` carries the fitted
coefficients; when that file is absent :func:`fuse` returns ``None`` and the
demo keeps working with the two independent rankers.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

MODELS = Path(__file__).resolve().parent / 'models'
FEATS = ('phys_z', 'gnn_z', 'phys_rr', 'gnn_rr', 'phys_gap', 'gnn_gap', 'agree')
TOP_K = 3


def _zscore(values: np.ndarray) -> np.ndarray:
    sd = float(values.std(ddof=1))
    return (values - values.mean()) / sd if sd > 0 else np.zeros_like(values)


def _ranks(values: np.ndarray) -> np.ndarray:
    """Descending ranks, ties broken by candidate order (P01..P27)."""
    order = sorted(range(len(values)), key=lambda i: (-float(values[i]), i))
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = np.arange(1, len(values) + 1, dtype=float)
    return ranks


def build_features(phys: dict[str, float], gnn: dict[str, float],
                   pipes: tuple[str, ...] | list[str]) -> list[dict]:
    """Per-sheet candidate features; order follows ``pipes``.

    ``phys`` and ``gnn`` must both cover every candidate. The features mirror
    the repair package: within-sheet z-scores, reciprocal ranks, the gap to the
    method's own top candidate ("how sure is this method") and a top-3
    agreement flag.
    """
    p = np.array([float(phys[p]) for p in pipes])
    g = np.array([float(gnn[p]) for p in pipes])
    pz, gz = _zscore(p), _zscore(g)
    pr, gr = _ranks(p), _ranks(g)
    rows = []
    for i, pipe in enumerate(pipes):
        agree = 1 if pr[i] <= TOP_K and gr[i] <= TOP_K else 0
        rows.append(dict(pipe=pipe, phys_z=float(pz[i]), gnn_z=float(gz[i]),
                         phys_rank=int(pr[i]), gnn_rank=int(gr[i]),
                         phys_rr=1.0 / float(pr[i]), gnn_rr=1.0 / float(gr[i]),
                         phys_gap=float(p[i] - p.max()), gnn_gap=float(g[i] - g.max()),
                         agree=agree))
    return rows


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -35.0, 35.0)))


@lru_cache(maxsize=1)
def load_model() -> dict | None:
    path = MODELS / 'fusion.json'
    if not path.exists():
        return None
    model = json.loads(path.read_text(encoding='utf-8'))
    if tuple(model.get('features', ())) != FEATS:
        raise RuntimeError('融合模型特征与代码不一致')
    return model


def model_card() -> dict | None:
    """Public, key-free view of the trained model for /api/benchmark."""
    model = load_model()
    if not model:
        return None
    return {k: model.get(k) for k in ('created', 'protocol', 'trained_on', 'blind')}


def fuse(phys: dict[str, float], gnn: dict[str, float],
         pipes: tuple[str, ...] | list[str], model: dict | None = None) -> dict | None:
    """Rank candidates with the learned fusion; ``None`` when no model is fitted."""
    model = load_model() if model is None else model
    if model is None:
        return None
    rows = build_features(phys, gnn, pipes)
    x = np.array([[r[f] for f in FEATS] for r in rows], dtype=float)
    coef = np.asarray([model['coef'][f] for f in FEATS], dtype=float)
    scores = _sigmoid(x @ coef + float(model['intercept']))
    order = sorted(range(len(rows)), key=lambda i: (-float(scores[i]), rows[i]['phys_rank'], i))
    fused_rank = np.empty(len(rows), dtype=int)
    fused_rank[order] = np.arange(1, len(rows) + 1)

    candidates = [dict(pipe=r['pipe'], fused_score=round(float(scores[i]), 4),
                       physics_rank=r['phys_rank'], graph_rank=r['gnn_rank'],
                       agree_top3=bool(r['agree']))
                  for i, r in enumerate(rows)]
    ranked = sorted(candidates, key=lambda c: (-c['fused_score'], c['physics_rank'], c['pipe']))

    phys_top = [r['pipe'] for r in sorted(rows, key=lambda r: r['phys_rank'])][:TOP_K]
    gnn_top = [r['pipe'] for r in sorted(rows, key=lambda r: r['gnn_rank'])][:TOP_K]
    overlap = sorted(set(phys_top) & set(gnn_top))
    same_top1 = phys_top[0] == gnn_top[0]
    if same_top1:
        level, label, hint = 'high', '高', '两种方法首选一致：按融合顺序优先核查第一候选。'
    elif overlap:
        level, label, hint = 'medium', '中', ('首选不一致，但前三条有重叠：先查融合第一，'
                                              '再补查另一方法的首选，避免漏掉分歧点。')
    else:
        level, label, hint = 'low', '低', ('两种方法前三条完全不重叠：建议按融合顺序多查一个点，'
                                           '先看压力变化最吻合的那条，并保留另一方法的首选作为对照。')
    return {
        'method': '学习式融合（物理指纹 × 图神经网络）',
        'ranking': [c['pipe'] for c in ranked],
        'candidates': ranked,
        'ranks': {r['pipe']: int(fused_rank[i]) for i, r in enumerate(rows)},
        'agreement': {
            'level': level, 'label': label, 'hint': hint,
            'top1_same': bool(same_top1),
            'physics_top3': phys_top, 'graph_top3': gnn_top,
            'top3_overlap': overlap, 'top3_overlap_count': len(overlap),
            'extra_check': gnn_top[0] if not same_top1 else None,
        },
        'model': {
            'protocol': model.get('protocol'),
            'trained_sheets': (model.get('trained_on') or {}).get('sheets'),
            'version': model.get('version'),
        },
    }
