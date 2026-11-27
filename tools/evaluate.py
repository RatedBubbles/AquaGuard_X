"""Paired blind evaluation; use the demo solver, not training-grid lookups, for truth."""
import json
from pathlib import Path
import numpy as np
from hydraulics import solve
from topology import JUNCTIONS, PIPE_IDS, SENSORS
from diagnosis import MODELS, NOISE_M, diagnose, layout_order

HEADS = (49, 61, 84)
LEVELS = (2, 7, 14, 26)
SEEDS = (801, 802, 803, 804)


def summary(ranks):
    r = np.array(ranks)
    return {f'top{k}': round(100*float(np.mean(r <= k)), 2) for k in (1, 3)} | {'n': len(r)}


def evaluate():
    rows = {(b,layout,method): [] for b in range(4,12) for layout in ('optimized','baseline') for method in ('physics','graph','centroid')}
    level_rows = {(l,m): [] for l in LEVELS for m in ('physics','graph','centroid')}
    random = [np.random.default_rng(s) for s in SEEDS]
    failure = None; max_balance = 0
    for h in HEADS:
        ref = np.array([n['pressure'] for n in solve(source_head=h,scenario_leak=False)['nodes']])
        for level in LEVELS:
            for pipe in PIPE_IDS:
                sim = solve(source_head=h,leak_lps=level,fault=pipe)
                max_balance = max(max_balance, sim['balance_error'])
                delta = np.array([n['pressure'] for n in sim['nodes']])-ref
                for seed, rng in zip(SEEDS, random):
                    obs = dict(zip(JUNCTIONS,np.round(delta + rng.normal(0,NOISE_M,len(delta)),2)))
                    for name, order in [('optimized',layout_order()),('baseline',SENSORS)]:
                        for b in range(4,12):
                            values = {j:obs[j] for j in order[:b]}
                            out = diagnose(h, values)
                            ranks = {'physics':[x['pipe'] for x in out['candidates']].index(pipe)+1,
                                     'graph':out['graph_ranking'].index(pipe)+1,
                                     'centroid':out['centroid_ranking'].index(pipe)+1}
                            for m, r in ranks.items():
                                rows[b,name,m].append(r)
                                if b == 8 and name == 'optimized': level_rows[level,m].append(r)
                            if failure is None and b == 8 and name == 'optimized' and min(ranks.values())>3:
                                failure = dict(fault=pipe,source_head=h,nominal_lps=level,noise_stream_seed=seed,
                                               deltas=values,ranks=ranks)
    report = dict(training='EPANET 2.2 via WNTR; 5 heads × 27 pipes × 7 nominal leak intensities',
                  test='Online demo solver; known topology, unseen heads AND nominal intensities',
                  test_heads=HEADS,test_nominal_lps=LEVELS,noise_seeds=SEEDS,noise_sd_m=NOISE_M,
                  independent_hydraulic_cases=len(HEADS)*len(LEVELS)*len(PIPE_IDS),max_balance_error_lps=max_balance,
                  budgets={str(b):{layout:{m:summary(rows[b,layout,m]) for m in ('physics','graph','centroid')}
                                     for layout in ('optimized','baseline')} for b in range(4,12)},
                  by_intensity_8_optimized={str(l):{m:summary(level_rows[l,m]) for m in ('physics','graph','centroid')} for l in LEVELS},
                  first_all_outside_top3=failure)
    dest = MODELS / 'benchmark.json'
    dest.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(report['budgets']['8'])); print('Max balance error (L/s):',max_balance)


if __name__ == '__main__':
    evaluate()

