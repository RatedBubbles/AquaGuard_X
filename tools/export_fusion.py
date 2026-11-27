"""Export per-sheet candidate scores for offline fusion training and evaluation.

The blind split reproduces, sheet for sheet, the 1,296 measurement sheets behind
``models/benchmark.json``: same heads / nominal intensities / pipes / noise
seeds and the same RNG consumption order as ``tools/evaluate.py``. The dev split
uses *disjoint* hydraulic conditions and noise seeds so the fused stacker can be
fitted without touching the blind sheets.

Output (default ``data/fusion``)::

    blind/phys.csv   sheet_id,node,score     node is a pipe ID here
    blind/gnn.csv    sheet_id,node,score
    blind/truth.csv  sheet_id,scenario_id,true_node
    blind/sheets.json   sheet_id -> {source_head, deltas}  (for parity probes)
    dev/...

Usage::

    python -m tools.export_fusion
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from diagnosis import MODELS, NOISE_M, layout_order, score_sheet
from hydraulics import solve
from topology import JUNCTIONS, PIPE_IDS

ROOT = Path(__file__).resolve().parent.parent
HEADS = (49, 61, 84)
LEVELS = (2, 7, 14, 26)
SEEDS = (801, 802, 803, 804)
DEV_HEADS = (47, 57, 72, 88)
DEV_LEVELS = (3, 9, 18, 29)
DEV_SEEDS = (901, 902, 903, 904)
BUDGET = 8


def sheets(heads, levels, seeds, budget, prefix):
    """Yield one record per noise sheet; mirrors tools/evaluate.py's RNG stream."""
    order = layout_order()[:budget]
    rngs = [np.random.default_rng(s) for s in seeds]
    for head in heads:
        ref = np.array([n['pressure'] for n in solve(source_head=head, scenario_leak=False)['nodes']])
        for level in levels:
            for pipe in PIPE_IDS:
                sim = solve(source_head=head, leak_lps=level, fault=pipe)
                delta = np.array([n['pressure'] for n in sim['nodes']]) - ref
                for seed, rng in zip(seeds, rngs):
                    obs = dict(zip(JUNCTIONS, np.round(delta + rng.normal(0, NOISE_M, len(delta)), 2)))
                    values = {j: float(obs[j]) for j in order}
                    out = score_sheet(head, values)
                    yield dict(sheet_id=f'{prefix}{head}_{level}_{pipe}_{seed}',
                               scenario_id=f'{prefix}{head}_{level}_{pipe}',
                               pipe=pipe, source_head=head, level=level, seed=seed,
                               deltas=values, scores=out['scores'])


def write_split(dest: Path, records, with_sheets: bool):
    dest.mkdir(parents=True, exist_ok=True)
    phys_rows, gnn_rows, truth_rows, meta = [], [], [], {}
    for r in records:
        sid = r['sheet_id']
        for pipe in PIPE_IDS:
            phys_rows.append((sid, pipe, repr(float(r['scores']['physics'][pipe]))))
            gnn_rows.append((sid, pipe, repr(float(r['scores']['graph'][pipe]))))
        truth_rows.append((sid, r['scenario_id'], r['pipe']))
        if with_sheets:
            meta[sid] = {'source_head': r['source_head'], 'deltas': r['deltas']}
    for name, rows in (('phys.csv', phys_rows), ('gnn.csv', gnn_rows)):
        with open(dest / name, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(('sheet_id', 'node', 'score'))
            w.writerows(rows)
    with open(dest / 'truth.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(('sheet_id', 'scenario_id', 'true_node'))
        w.writerows(truth_rows)
    if with_sheets:
        (dest / 'sheets.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    return len(truth_rows)


def physics_top3(records):
    hits = 0
    for r in records:
        ranked = sorted(PIPE_IDS, key=lambda p: -r['scores']['physics'][p])
        hits += ranked.index(r['pipe']) < 3
    return 100.0 * hits / max(len(records), 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', default=str(ROOT / 'data' / 'fusion'))
    ap.add_argument('--budget', type=int, default=BUDGET)
    ap.add_argument('--skip-dev', action='store_true')
    ap.add_argument('--limit', type=int, default=0, help='只导出前 N 张单，用于快速自测')
    args = ap.parse_args()
    out = Path(args.out)
    if args.limit:
        import itertools
        blind = list(itertools.islice(sheets(HEADS, LEVELS, SEEDS, args.budget, 'B'), args.limit))
        dev = [] if args.skip_dev else list(itertools.islice(
            sheets(DEV_HEADS, DEV_LEVELS, DEV_SEEDS, args.budget, 'D'), args.limit))
    else:
        blind = list(sheets(HEADS, LEVELS, SEEDS, args.budget, 'B'))
        dev = [] if args.skip_dev else list(sheets(DEV_HEADS, DEV_LEVELS, DEV_SEEDS, args.budget, 'D'))
    n_blind = write_split(out / 'blind', blind, with_sheets=True)
    print(f'盲测：{n_blind} 张单，物理指纹 Top-3 {physics_top3(blind):.2f}%', end='')
    bench = json.loads((MODELS / 'benchmark.json').read_text(encoding='utf-8'))
    print(f"（benchmark.json 为 {bench['budgets'][str(args.budget)]['optimized']['physics']['top3']:.2f}%）")
    if dev:
        n_dev = write_split(out / 'dev', dev, with_sheets=False)
        print(f'开发集：{n_dev} 张单，物理指纹 Top-3 {physics_top3(dev):.2f}%')
    print('输出目录：', out)


if __name__ == '__main__':
    main()
