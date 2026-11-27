"""Build labelled pressure differences with WNTR / EPANET 2.2 (offline only)."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import wntr
from topology import JUNCTIONS, PIPE_IDS, NM, PIPES


def epanet_pressure(head, fault, nominal_lps, prefix):
    w = wntr.network.WaterNetworkModel()
    h = w.options.hydraulic
    h.inpfile_units = 'LPS'
    h.demand_model, h.minimum_pressure, h.required_pressure = 'PDA', 0, 20
    h.accuracy = 0.00001
    w.options.time.duration = 0
    w.add_reservoir('SRC', base_head=float(head))
    for j in JUNCTIONS:
        w.add_junction(j, base_demand=NM[j]['demand']/1000, elevation=NM[j]['z'])
    for p in PIPES:
        a, b = p['a'], p['b']
        segments = [(p['id'], a, b, p['length'])]
        if p['id'] == fault:
            w.add_junction('LEAK', elevation=(NM[a]['z'] + NM[b]['z'])/2)
            # m³/s per sqrt(m); nominal intensity defined at 25 m pressure.
            w.get_node('LEAK').emitter_coefficient = nominal_lps / 1000 / 5
            segments = [('segA', a, 'LEAK', p['length']/2), ('segB', 'LEAK', b, p['length']/2)]
        for name, start, end, length in segments:
            w.add_pipe(name, start, end, length=length, diameter=p['diameter'], roughness=120)
    out = wntr.sim.EpanetSimulator(w).run_sim(file_prefix=str(prefix), version=2.2, convergence_error=True)
    return out.node['pressure'].loc[0, list(JUNCTIONS)].to_numpy().astype(float)


def build():
    heads = np.array([45, 54, 66, 78, 90])
    strengths = np.array([1, 4, 8, 11, 16, 22, 30])
    signatures = np.empty((len(heads), len(PIPE_IDS), len(strengths), len(JUNCTIONS)), np.float32)
    with TemporaryDirectory() as folder:
        prefix = Path(folder) / 'network'
        for i, head in enumerate(heads):
            ref = epanet_pressure(head, None, 0, prefix)
            for j, pipe in enumerate(PIPE_IDS):
                for k, strength in enumerate(strengths):
                    signatures[i,j,k] = epanet_pressure(head, pipe, strength, prefix) - ref
    dest = Path(__file__).resolve().parents[1] / 'models' / 'fingerprints.npz'
    np.savez_compressed(dest, heads=heads, strengths=strengths, signatures=signatures,
                        nodes=JUNCTIONS, pipes=PIPE_IDS)
    print(f'{signatures.shape}: {dest}')


if __name__ == '__main__':
    build()
