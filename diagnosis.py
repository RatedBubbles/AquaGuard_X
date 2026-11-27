"""Blind localisation on the fictional network. Neither ranker accepts scenario truth."""
from functools import lru_cache
from pathlib import Path
import numpy as np
from fusion import fuse
from third_party.leakagent2.graphrag_tool import GraphRAGTool
from topology import JUNCTIONS, PIPE_IDS, PIPES

MODELS = Path(__file__).resolve().parent / 'models'
NOISE_M = 0.22


@lru_cache(maxsize=1)
def library():
    with np.load(MODELS / 'fingerprints.npz', allow_pickle=False) as f:
        if tuple(f['nodes']) != JUNCTIONS or tuple(f['pipes']) != PIPE_IDS:
            raise RuntimeError('指纹库与管网不匹配')
        return f['heads'], f['strengths'], f['signatures']


@lru_cache(maxsize=1)
def layout_order():
    """Design once using *all training scenarios*, before observing any incident."""
    response = library()[2].reshape(-1, len(JUNCTIONS)).astype(float)
    gram = np.eye(len(JUNCTIONS)) + response.T @ response / (len(response)*NOISE_M**2)
    chosen = []
    for _ in range(11):
        def gain(i):
            ix = chosen + [i]
            return np.linalg.slogdet(gram[np.ix_(ix, ix)])[1]
        chosen.append(max((i for i in range(len(JUNCTIONS)) if i not in chosen), key=gain))
    return tuple(JUNCTIONS[i] for i in chosen)


def adjacency():
    a = np.eye(len(JUNCTIONS), dtype=np.float32)
    for p in PIPES:
        if p['a'] in JUNCTIONS and p['b'] in JUNCTIONS:
            i, j = JUNCTIONS.index(p['a']), JUNCTIONS.index(p['b'])
            a[i,j] = a[j,i] = 1
    return a / a.sum(axis=1, keepdims=True)


ADJ = adjacency()


def features(delta, mask, head):
    """Batch-compatible; zero-filled missing nodes always carry an explicit mask."""
    x = delta * mask
    scale = np.maximum(0.3, np.max(np.abs(x), axis=-1, keepdims=True))
    return np.stack((x / scale, np.arcsinh(x), mask,
                     np.ones_like(x) * ((head-65)/25)), axis=-1).astype(np.float32)


@lru_cache(maxsize=1)
def weights():
    with np.load(MODELS / 'graph.npz', allow_pickle=False) as f:
        return dict(f)


def graph_logits(x, w):
    for i in (1, 2):
        x = np.concatenate([x, ADJ @ x], axis=-1)
        x = np.maximum(0, x @ w[f'w{i}'] + w[f'b{i}'])
    hidden = np.maximum(0, x.reshape(-1) @ w['w3'] + w['b3'])
    return hidden @ w['w4'] + w['b4']


class PipeCentroids(GraphRAGTool):
    """Use upstream ranking unchanged; map our pipe IDs to its integer partitions.

    Upstream reads a JSON bank; the demo already keeps the same information in
    memory. Restrict centroids and observations to the *same* monitored nodes.
    """
    def __init__(self, templates, ids):
        self.order = [JUNCTIONS[i] for i in ids]
        self.centroids = dict(enumerate(templates.mean(axis=1)))


def score_sheet(source_head, deltas):
    """Two independent rankers on one sheet; raw scores feed offline fusion training."""
    if not 45 <= source_head <= 90 or not 4 <= len(deltas) <= 11:
        raise ValueError('需要 45–90 m 水头、4–11 个监测点')
    if not deltas.keys() <= set(JUNCTIONS) or not all(np.isfinite(v) for v in deltas.values()):
        raise ValueError('未知监测节点或无效压差')
    ids = [JUNCTIONS.index(j) for j in JUNCTIONS if j in deltas]
    y = np.array([deltas[JUNCTIONS[i]] for i in ids], dtype=float)
    heads, strengths, bank = library()
    hi = np.clip(np.searchsorted(heads, source_head), 1, len(heads)-1)
    frac = (source_head-heads[hi-1])/(heads[hi]-heads[hi-1])
    templates = ((1-frac)*bank[hi-1] + frac*bank[hi])[:,:,ids]
    # Project the observed vector onto each pipe's piecewise-linear response curve.
    start, direction = templates[:,:-1], np.diff(templates, axis=1)
    t = np.clip(((y-start)*direction).sum(-1) / np.maximum((direction**2).sum(-1),1e-12), 0, 1)
    mse = ((start+t[:,:,None]*direction-y)**2).mean(-1)
    k = mse.argmin(1)
    error = mse[np.arange(len(k)), k]
    est = strengths[k] + t[np.arange(len(k)), k] * np.diff(strengths)[k]
    physical = [dict(pipe=PIPE_IDS[i], error=round(float(error[i]), 5), estimated_nominal_lps=round(float(est[i]), 1))
                for i in np.argsort(error, kind='stable')]
    delta = np.zeros(len(JUNCTIONS)); mask = np.zeros_like(delta)
    delta[ids], mask[ids] = y, 1
    logits = graph_logits(features(delta, mask, source_head), weights())
    upstream = PipeCentroids(templates, ids).rank_partitions(deltas, top_k=len(PIPE_IDS))
    return {'candidates': physical,
            'centroid_ranking': [PIPE_IDS[i] for i, _ in upstream],
            'graph_ranking': [PIPE_IDS[i] for i in np.argsort(-logits, kind='stable')],
            'scores': {'physics': {PIPE_IDS[i]: -float(error[i]) for i in range(len(PIPE_IDS))},
                       'graph': {PIPE_IDS[i]: float(logits[i]) for i in range(len(PIPE_IDS))}}}


def diagnose(source_head, deltas):
    """Blind diagnosis: two independent rankers plus the learned fusion ranking."""
    out = score_sheet(source_head, deltas)
    scores = out.pop('scores')
    out['fusion'] = fuse(scores['physics'], scores['graph'], PIPE_IDS)
    return out

@lru_cache(maxsize=1)
def benchmark_report():
    import json
    return json.loads((MODELS / 'benchmark.json').read_text(encoding='utf-8'))
