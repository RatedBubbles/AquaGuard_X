"""Model selection on the *dev split only* — never touches the blind split.

The repair plan forbids tuning the fusion on the 1,296 blind sheets. This script
therefore scores candidate fusion rules with grouped cross-validation inside the
dev set (same scenario = same hydraulic case), picks the best one, and reports
the table. ``tools.fusion_eval`` then fits that choice on the full dev set and
evaluates the blind split once.

Usage::

    python -m tools.fusion_dev_select
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import fusion
from topology import PIPE_IDS
from tools.fusion_eval import (ROOT, graph_scores, load_samples, phys_scores,
                               summarize, truth_ranks)

DEV = ROOT / 'data/fusion/dev'
SUBSETS = {
    'all7': fusion.FEATS,
    'no_gap': ('phys_z', 'gnn_z', 'phys_rr', 'gnn_rr', 'agree'),
    'rank_only': ('phys_rr', 'gnn_rr', 'agree'),
}


def fit_model(name, subset, x, y):
    if name.startswith('logreg_std'):
        C = float(name.rsplit('_C', 1)[1]) if '_C' in name else 1.0
        model = make_pipeline(StandardScaler(),
                              LogisticRegression(C=C, class_weight='balanced', max_iter=5000))
    elif name == 'logreg_raw':
        model = LogisticRegression(C=1.0, class_weight='balanced', max_iter=5000)
    elif name == 'hgb':
        model = HistGradientBoostingClassifier(max_depth=3, max_iter=120, learning_rate=0.06,
                                               l2_regularization=1.0, random_state=0)
    else:
        raise ValueError(name)
    model.fit(x, y)
    return model


def probabilities(model, samples, subset):
    out = {}
    for s in samples:
        x = np.asarray([[r[f] for f in subset] for r in s['rows']], dtype=float)
        out[s['sheet']] = {r['pipe']: float(model.predict_proba(x)[i, 1])
                           for i, r in enumerate(s['rows'])}
    return out


def main():
    samples = load_samples(DEV / 'phys.csv', DEV / 'gnn.csv', DEV / 'truth.csv')
    groups = np.array([s['scenario'] for s in samples])
    splits = list(GroupKFold(n_splits=5).split(np.arange(len(samples)), groups=groups))

    methods = {}
    for name in ('logreg_raw', 'logreg_std_C0.01', 'logreg_std_C0.1', 'logreg_std_C1.0', 'hgb'):
        subset = SUBSETS['all7']
        oof = {}
        for tr_idx, te_idx in splits:
            tr = [samples[i] for i in tr_idx]
            te = [samples[i] for i in te_idx]
            x = np.asarray([[r[f] for f in subset] for s in tr for r in s['rows']], dtype=float)
            y = np.asarray([int(r['pipe'] == s['truth']) for s in tr for r in s['rows']])
            model = fit_model(name, subset, x, y)
            oof.update(probabilities(model, te, subset))
        methods[name] = oof

    for subset_name in ('no_gap', 'rank_only'):
        subset = SUBSETS[subset_name]
        oof = {}
        for tr_idx, te_idx in splits:
            tr = [samples[i] for i in tr_idx]
            te = [samples[i] for i in te_idx]
            x = np.asarray([[r[f] for f in subset] for s in tr for r in s['rows']], dtype=float)
            y = np.asarray([int(r['pipe'] == s['truth']) for s in tr for r in s['rows']])
            model = fit_model('logreg_std_C0.1', subset, x, y)
            oof.update(probabilities(model, te, subset))
        methods[f'logreg_std_C0.1_{subset_name}'] = oof

    # 不学习的排名规则
    methods['rank_sum'] = {s['sheet']: {r['pipe']: -(r['phys_rank'] + r['gnn_rank']) for r in s['rows']}
                           for s in samples}
    methods['rank_min'] = {s['sheet']: {r['pipe']: -min(r['phys_rank'], r['gnn_rank']) for r in s['rows']}
                           for s in samples}
    methods['physics_only'] = phys_scores(samples)
    methods['graph_only'] = graph_scores(samples)

    table = {}
    for name, scores in methods.items():
        ranks = truth_ranks(samples, scores)
        table[name] = summarize(ranks)
    best = max(table, key=lambda k: (table[k]['top3'], table[k]['top1']))
    out = {'protocol': '开发集内按工况分组 5 折交叉验证（未接触盲测集）',
           'n_sheets': len(samples), 'methods': table, 'best': best}
    dest = ROOT / 'results/fusion_dev_selection.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for name, m in sorted(table.items(), key=lambda kv: -kv[1]['top3']):
        print(f"{name:<28}Top-1 {m['top1']:.2%}  Top-3 {m['top3']:.2%}  Top-5 {m['top5']:.2%}")
    print('最佳（按开发集 Top-3）：', best)
    print('输出：', dest)


if __name__ == '__main__':
    main()
