"""Transparent, reproducible steady-state hydraulic prototype.

Uses nodal continuity and Hazen-Williams head-loss approximation. It is NOT
EPANET/WNTR and must not be used to operate real water infrastructure.
"""
from __future__ import annotations
import math
import numpy as np
import networkx as nx
from scipy.optimize import root, least_squares

from topology import NODES, PIPES, NM, PM, SENSORS, JUNCTIONS
from diagnosis import NOISE_M, diagnose, layout_order, benchmark_report

def resistance(length, diameter):
    return 10.67 * length / ((120.0 ** 1.852) * (diameter ** 4.8704))


def solve(*, fault='P12', leak_lps=10., source_head=54., closed=(), scenario_leak=True):
    """Compute heads and flows for a pressure dependent demand network.

    Demand is capped at design demand above 20m pressure, and proportional to
    sqrt(pressure/20m) below that threshold (a simplified PDD rule).
    """
    closed=frozenset(closed)
    entries=[]
    for p in PIPES:
        if p['id'] in closed: continue
        if scenario_leak and p['id']==fault and leak_lps>0:
            entries.append(dict(id=p['id']+'a', a=p['a'],b='LEAK',length=p['length']/2,diameter=p['diameter']))
            entries.append(dict(id=p['id']+'b', a='LEAK',b=p['b'],length=p['length']/2,diameter=p['diameter']))
        else:
            entries.append(p)
    g=nx.Graph();g.add_nodes_from(n['id'] for n in NODES)
    if any(p['a']=='LEAK' or p['b']=='LEAK' for p in entries): g.add_node('LEAK')
    for p in entries:g.add_edge(p['a'],p['b'])
    reachable=nx.node_connected_component(g,'SRC')
    variables=sorted(reachable-{'SRC'})
    idx={node:j for j,node in enumerate(variables)}
    faultpipe=PM.get(fault,PM['P12'])
    leak_z=(NM[faultpipe['a']]['z']+NM[faultpipe['b']]['z'])/2
    z={'LEAK':leak_z, **{n['id']:n['z'] for n in NODES}}
    edge_active=[(p['a'],p['b'],resistance(p['length'],p['diameter']),p['id']) for p in entries if p['a'] in reachable and p['b'] in reachable]

    def evaluate(h_arr, full=False):
        heads={'SRC':source_head, **{k:float(h_arr[j]) for k,j in idx.items()}}
        residual={k:0. for k in variables}
        flows={}
        for a,b,r,pid in edge_active:
            dh=heads[a]-heads[b]
            # Hazen-Williams inverse power: pressure-head drop -> volumetric flow
            q=math.copysign((abs(dh)/r)**(1./1.852),dh) if abs(dh)>1e-13 else 0.
            flows[pid]=q*1000
            if a in residual:residual[a]-=q*1000
            if b in residual:residual[b]+=q*1000
        supply={}
        for k in variables:
            press=max(0.,heads[k]-z[k])
            factor=min(1.,math.sqrt(press/20.))
            if k=='LEAK':
                use=leak_lps*min(2.,math.sqrt(press/25.))
            else:
                use=NM[k]['demand']*factor
            residual[k]-=use
            supply[k]=use
        if full:return heads,flows,supply
        return np.array([residual[k] for k in variables])

    if variables:
        guess=np.array([source_head-6. for k in variables],dtype=float)
        sol=root(evaluate, guess, method='hybr', options={'maxfev':1300})
        if (not sol.success) or np.max(np.abs(evaluate(sol.x)))>0.08:
            fit=least_squares(evaluate,sol.x if np.all(np.isfinite(sol.x)) else guess,max_nfev=850,ftol=1e-10,xtol=1e-10)
            result=fit.x
        else:result=sol.x
        heads,flows,supply=evaluate(result,True)
        max_err=float(np.max(np.abs(evaluate(result))))
    else:
        heads={'SRC':source_head};flows={};supply={};max_err=0.

    data=[]
    unmet=0.; weighted_unmet=0.; satisfied=0.; total=0.; weighted_total=0.; weighted_satisfied=0.
    for n in NODES:
        nid=n['id'];h=heads.get(nid,n['z']);p=max(0.,h-n['z']) if nid in reachable else 0.
        delivered=supply.get(nid,0.)
        if n['type']=='source':continue
        need=n['demand'];weight=n['priority'];total+=need;weighted_total+=need*weight
        unmet+=need-delivered;weighted_unmet+=(need-delivered)*weight;satisfied+=delivered;weighted_satisfied+=delivered*weight
        data.append(dict(id=nid,pressure=round(p,2),head=round(h,2),delivered=round(delivered,3),demand=need,ratio=round(100*delivered/need,1),connected=nid in reachable))
    pipe_flows={p['id']:round(flows.get(p['id'],0.)+flows.get(p['id']+'a',0.) if scenario_leak and p['id']==fault else flows.get(p['id'],0.),3) for p in PIPES}
    actual_leak=supply.get('LEAK',0.)
    return dict(nodes=data,pipe_flows=pipe_flows,leak_lps=round(actual_leak,3),source_head=source_head,
                service_pct=round(100*satisfied/total,2),weighted_service_pct=round(100*weighted_satisfied/weighted_total,2),
                unmet_lps=round(unmet,3),weighted_unmet=round(weighted_unmet,3),balance_error=round(max_err,5),
                closed=list(closed))


def sample_scenario(fault, leak_lps, source_head, sensor_count, seed):
    if fault not in PM:raise ValueError('未知管段')
    if not (1<=leak_lps<=30 and 45<=source_head<=90 and 4<=sensor_count<=len(SENSORS)):
        raise ValueError('参数超出允许范围')
    healthy=solve(fault=fault,leak_lps=0,source_head=source_head,scenario_leak=False)
    before=solve(fault=fault,leak_lps=leak_lps,source_head=source_head)
    ref={x['id']:x['pressure'] for x in healthy['nodes']}
    obs={x['id']:x['pressure'] for x in before['nodes']}
    sensors = list(layout_order()[:sensor_count])
    # Draw noise in stable junction order; the same physical reading is shared by methods.
    rng = np.random.default_rng(seed)
    delta = {s: round(obs[s]-ref[s]+float(rng.normal(0, NOISE_M)), 2) for s in JUNCTIONS}
    measured = {s:delta[s] for s in sensors}
    return healthy, before, measured


def run_experiment(fault='P12',leak_lps=11.,source_head=54.,sensor_count=8,seed=17):
    healthy, before, measured = sample_scenario(fault, leak_lps, source_head, sensor_count, seed)
    sensors = list(measured)
    ref = {x['id']:x['pressure'] for x in healthy['nodes']}
    diagnosis = diagnose(source_head, measured)
    candidates = diagnosis['candidates']
    graph = diagnosis['graph_ranking']
    metrics = benchmark_report()['budgets'][str(sensor_count)]
    near=PM[fault];candidates_closure=[p['id'] for p in PIPES if p['id']!=fault and (p['a'] in (near['a'],near['b']) or p['b'] in (near['a'],near['b']))]
    extra=candidates_closure[0] if candidates_closure else 'P01'
    options=[
       dict(id='observe',name='保持供水 / 持续观测',closed=[],boost=0,action='不关闭管段，继续承担漏损与水压风险'),
       dict(id='precise',name='精确隔离故障管段',closed=[fault],boost=0,action='关闭故障管段阀门；以水力模型评估服务影响'),
       dict(id='conservative',name='扩大隔离范围',closed=[fault,extra],boost=0,action='同时隔离相邻管段，防止波及周边'),
       dict(id='pressure',name='精确隔离 + 水厂增压',closed=[fault],boost=5,action='隔离故障管段后，测试水厂额外提升5米扬程'),
    ]
    for o in options:
        after=solve(fault=fault,leak_lps=leak_lps,source_head=source_head+o['boost'],closed=o['closed'])
        o['result']=after
        # Explicit transparent decision preference, not measured economic cost
        o['cost']=round(after['weighted_unmet']+2.2*after['leak_lps']+4.0*len(o['closed'])+0.7*o['boost'],2)
    selected=min(options,key=lambda x:x['cost'])
    return dict(nodes=NODES,pipes=PIPES,healthy=healthy,before=before,options=options,recommended=selected['id'],
                fault=fault,leak_lps=leak_lps,source_head=source_head,sensors=sensors,fusion=diagnosis.get('fusion'),
                sensor_design=dict(optimized=sensors,baseline=SENSORS[:sensor_count],
                optimized_score=metrics['optimized']['physics'],baseline_score=metrics['baseline']['physics'],
                graph_score=metrics['optimized']['graph']),
                sensor_observations=[dict(id=s,healthy=ref[s],observed=round(ref[s]+measured[s],2),delta=measured[s]) for s in sensors],
                graph_ranking=graph[:8],graph_true_rank=graph.index(fault)+1,
                candidates=candidates[:8],true_rank=next((i+1 for i,a in enumerate(candidates) if a['pipe']==fault),None),
                caveat='在线工况为教学级稳态近似，离线诊断指纹来自 EPANET；非真实工程操作建议。仿真中直接关闭故障管段等价于具有该处隔离阀。')


