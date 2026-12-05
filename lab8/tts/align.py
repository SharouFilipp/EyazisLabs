import numpy as np

from .features import mfcc, deltas
from .phones import MANNER

N_STATES = 3


def cmvn(c: np.ndarray) -> np.ndarray:
    return (c - c.mean(0)) / (c.std(0) + 1e-6)


def feats(x: np.ndarray) -> np.ndarray:
    c = mfcc(x)
    return cmvn(np.hstack([c, deltas(c)]))


def dtw_path(A: np.ndarray, B: np.ndarray, band: float = 0.25):
    n, m = len(A), len(B)
    an = A / (np.linalg.norm(A, axis=1, keepdims=True) + 1e-9)
    bn = B / (np.linalg.norm(B, axis=1, keepdims=True) + 1e-9)
    cost = 1 - an @ bn.T
    w = int(max(band * max(n, m), abs(n - m) + 10))
    jj = np.arange(m)
    diag = np.arange(n) * (m - 1) / max(n - 1, 1)
    cost[np.abs(jj[None, :] - diag[:, None]) > w] = 1e6
    D = np.full((n, m), np.inf)
    back = np.zeros((n, m), np.int8)
    row = np.cumsum(cost[0])
    D[0] = row
    back[0, 1:] = 2
    for i in range(1, n):
        prev = D[i - 1]
        diag_v = np.concatenate([[np.inf], prev[:-1]])
        V = np.minimum(diag_v, prev) + cost[i]
        src = np.where(diag_v <= prev, 0, 1)
        C = np.cumsum(cost[i])
        best = np.minimum.accumulate(V - C)
        D[i] = C + best
        horiz = (V - C) > best + 1e-12
        back[i] = np.where(horiz, 2, src)
    i, j = n - 1, m - 1
    path = [(i, j)]
    while i > 0 or j > 0:
        b = back[i, j]
        if i == 0:
            j -= 1
        elif j == 0:
            i -= 1
        elif b == 0:
            i, j = i - 1, j - 1
        elif b == 1:
            i -= 1
        else:
            j -= 1
        path.append((i, j))
    return path[::-1], D[-1, -1] / (n + m)


def map_boundaries(path, ref_bounds_frames, n_target):
    path = np.array(path)
    out = []
    for b in ref_bounds_frames:
        sel = path[path[:, 0] == min(b, path[-1, 0])][:, 1]
        out.append(int(np.median(sel)) if len(sel) else int(b * n_target / max(path[-1, 0], 1)))
    out = np.maximum.accumulate(np.array(out))
    return np.clip(out, 0, n_target)


class PhoneModels:

    def __init__(self, dim):
        self.dim = dim
        self.mean, self.var = {}, {}

    def fit(self, segments, var_floor):
        by_class = {}
        allf = []
        for (ph, s), lst in segments.items():
            X = np.vstack(lst)
            allf.append(X)
            by_class.setdefault((MANNER.get(ph, 'pause'), s), []).append(X)
        G = np.vstack(allf)
        gm, gv = G.mean(0), G.var(0)
        cls = {k: (np.vstack(v).mean(0), np.vstack(v).var(0)) for k, v in by_class.items()}
        self.mean, self.var = {}, {}
        for (ph, s), lst in segments.items():
            X = np.vstack(lst)
            cm, cv = cls.get((MANNER.get(ph, 'pause'), s), (gm, gv))
            lam = min(1.0, len(X) / 30)
            mu = lam * X.mean(0) + (1 - lam) * cm
            va = lam * X.var(0) + (1 - lam) * cv if len(X) > 1 else cv
            self.mean[(ph, s)] = mu
            self.var[(ph, s)] = np.maximum(va, var_floor * gv)
        self.class_models = cls
        self.global_model = (gm, gv)

    def loglik(self, X, key):
        if key in self.mean:
            mu, va = self.mean[key], self.var[key]
        else:
            mu, va = self.class_models.get((MANNER.get(key[0], 'pause'), key[1]), self.global_model)
        return -0.5 * (np.sum((X - mu) ** 2 / va, axis=1) + np.sum(np.log(2 * np.pi * va)))


def viterbi_align(X, labels, optional, models: PhoneModels, min_frames=1):
    T = len(X)
    S = len(labels) * N_STATES
    ll = np.empty((T, S))
    cache = {}
    for k, ph in enumerate(labels):
        for s in range(N_STATES):
            key = (ph, s)
            if key not in cache:
                cache[key] = models.loglik(X, key)
            ll[:, k * N_STATES + s] = cache[key]
    log_stay, log_next = np.log(0.6), np.log(0.4)
    skip_into = np.full(S, False)
    for k, opt in enumerate(optional):
        if opt and k + 1 < len(labels) and k > 0:
            skip_into[(k + 1) * N_STATES] = True
    delta = np.full(S, -np.inf)
    delta[0] = ll[0, 0]
    if optional[0] and S > N_STATES:
        delta[N_STATES] = ll[0, N_STATES]
    bp = np.zeros((T, S), np.int32)
    idx = np.arange(S)
    for t in range(1, T):
        stay = delta + log_stay
        nxt = np.concatenate([[-np.inf], delta[:-1]]) + log_next
        skp = np.concatenate([[-np.inf] * (N_STATES + 1), delta[:-(N_STATES + 1)]]) + log_next
        skp = np.where(skip_into, skp, -np.inf)
        cand = np.stack([stay, nxt, skp])
        arg = np.argmax(cand, axis=0)
        delta = cand[arg, idx] + ll[t]
        bp[t] = idx - np.array([0, 1, N_STATES + 1])[arg]
    end = S - 1
    states = np.empty(T, np.int32)
    s = end
    for t in range(T - 1, -1, -1):
        states[t] = s
        s = bp[t, s]
    ph_of_frame = states // N_STATES
    starts = []
    for k in range(len(labels)):
        w = np.where(ph_of_frame == k)[0]
        starts.append(int(w[0]) if len(w) else None)
    nxt_start = T
    for k in range(len(labels) - 1, -1, -1):
        if starts[k] is None:
            starts[k] = nxt_start
        nxt_start = starts[k]
    return starts, states


def state_segments(X, labels, starts, states):
    seg = {}
    for t, s in enumerate(states):
        k, st = divmod(int(s), N_STATES)
        seg.setdefault((labels[k], st), []).append(X[t:t + 1])
    return seg


def split_states(X, labels, starts):
    seg = {}
    bounds = list(starts) + [len(X)]
    for k, ph in enumerate(labels):
        a, b = bounds[k], bounds[k + 1]
        if b <= a:
            continue
        cuts = np.linspace(a, b, N_STATES + 1).astype(int)
        for s in range(N_STATES):
            if cuts[s + 1] > cuts[s]:
                seg.setdefault((ph, s), []).append(X[cuts[s]:cuts[s + 1]])
    return seg
