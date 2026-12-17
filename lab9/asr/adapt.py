
import numpy as np

from .lab8_bridge import MANNER


def _softmax_rows(a: np.ndarray) -> np.ndarray:
    a = a - a.max(axis=1, keepdims=True)
    e = np.exp(a)
    return e / np.maximum(e.sum(axis=1, keepdims=True), 1e-300)


def adapt(model, recordings: list[dict], tau: float = 8.0, log=None):
    
    say = log or (lambda _s: None)
    m = model.copy()
    S, K, D = m.means.shape
    sums = np.zeros_like(m.means)
    counts = np.zeros((S, K), np.float64)
    for r in recordings:
        feats = r['feats']
        if len(feats) == 0:
            continue
        path = model.viterbi_states(feats, r['phones'])
        for sid in np.unique(path):
            frames = feats[path == sid]
            diff = frames[:, None, :] - model.means[sid][None, :, :]
            logp = (-0.5 * np.sum(np.log(2 * np.pi * model.vars[sid]), axis=1)[None, :]
                    - 0.5 * np.einsum('tkd,kd->tk', diff * diff, 1.0 / model.vars[sid])
                    + np.log(np.maximum(model.weights[sid], 1e-9))[None, :])
            g = _softmax_rows(logp)
            sums[sid] += g.T @ frames
            counts[sid] += g.sum(axis=0)
    old = model.means
    new = m.means.copy()
    for s in range(S):
        for k in range(K):
            if counts[s, k] > 0:
                new[s, k] = (tau * old[s, k] + sums[s, k]) / (tau + counts[s, k])
    by_class: dict[str, list[np.ndarray]] = {}
    for s in range(S):
        if counts[s].sum() <= 0:
            continue
        cls = MANNER.get(model.state_label(s), 'other')
        shift = (new[s] - old[s]).mean(axis=0)
        by_class.setdefault(cls, []).append(shift)
    class_shift = {c: np.mean(v, axis=0) for c, v in by_class.items()}
    unseen = 0
    for s in range(S):
        if counts[s].sum() <= 0:
            cls = MANNER.get(model.state_label(s), 'other')
            if cls in class_shift:
                new[s] = old[s] + class_shift[cls]
                unseen += 1
    m.means = new.astype(np.float32)
    m.meta = dict(model.meta)
    m.meta.update({'adapted': True, 'tau': tau, 'adapt_recordings': len(recordings),
                   'adapted_states': int((counts.sum(axis=1) > 0).sum()), 'shifted_states': unseen})
    say(f'MAP: подстроено состояний {(counts.sum(axis=1) > 0).sum()} из {S}, '
        f'сдвинуто по классам {unseen}')
    return m
