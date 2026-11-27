"""Train two message-passing layers on EPANET examples; export small NumPy weights."""
import numpy as np
import torch
from torch import nn
from diagnosis import ADJ, MODELS, NOISE_M, features, graph_logits, layout_order, library
from topology import JUNCTIONS, SENSORS


class GraphRanker(nn.Module):
    def __init__(self, n_pipes):
        super().__init__()
        self.layers = nn.ModuleList([nn.Linear(8, 24), nn.Linear(48, 16),
                                     nn.Linear(len(JUNCTIONS)*16, 128), nn.Linear(128, n_pipes)])
        self.register_buffer('adj', torch.tensor(ADJ))

    def forward(self, x):
        for layer in self.layers[:2]:
            x = layer(torch.cat([x, self.adj @ x], dim=-1)).relu()
        return self.layers[3](self.layers[2](x.flatten(1)).relu())


def train():
    seed, steps, batch = 202611, 1700, 256
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    heads, strengths, bank = library()
    layouts = [[JUNCTIONS.index(j) for j in layout] for layout in (layout_order(), SENSORS)]
    masks = []
    for layout in layouts:
        for budget in range(4, 12):
            m = np.zeros(len(JUNCTIONS)); m[layout[:budget]] = 1; masks.append(m)
    masks = np.array(masks)
    net = GraphRanker(bank.shape[1]); opt = torch.optim.Adam(net.parameters(), lr=0.002)
    for step in range(steps):
        hi = rng.integers(len(heads), size=batch); pi = rng.integers(bank.shape[1], size=batch)
        si = rng.integers(len(strengths), size=batch)
        delta = bank[hi, pi, si] + rng.normal(0, NOISE_M, (batch,len(JUNCTIONS)))
        mask = masks[rng.integers(len(masks), size=batch)].copy()
        # Expose the learner to arbitrary sensor subsets as well as the two demo layouts.
        for row in mask[:batch//8]:
            rng.shuffle(row)
        x = features(delta, mask, heads[hi,None]); y = torch.tensor(pi, dtype=torch.long)
        opt.zero_grad(); loss = nn.functional.cross_entropy(net(torch.tensor(x)), y)
        loss.backward(); opt.step()
        if step == 1299:
            opt.param_groups[0]['lr'] = 0.0006
    w = {}
    for i, layer in enumerate(net.layers, start=1):
        w[f'w{i}'] = layer.weight.detach().numpy().T
        w[f'b{i}'] = layer.bias.detach().numpy()
    np.testing.assert_allclose(graph_logits(x[0], w), net(torch.tensor(x[:1])).detach().numpy()[0], atol=0.001)
    np.savez_compressed(MODELS / 'graph.npz', **w)
    print(f'GraphRanker: {steps} batches x {batch}; train seed {seed}; NumPy parity OK')


if __name__ == '__main__':
    train()
