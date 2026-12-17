import json
import os

import numpy as np
import soundfile as sf

from .features import FS, HOP, features, to_fs
from .lab8_bridge import ALL, MANNER, PAUSE, load_recording

LOG2 = float(np.log(0.5))
N_STATES = len(ALL) * 3


def _floor_var(feats: np.ndarray) -> np.ndarray:
    
    g = feats.var(axis=0) if len(feats) else np.ones(feats.shape[1] if len(feats) else 39)
    return np.maximum(g * 1e-3, 1e-4)


class AcousticModel:
    

    def __init__(self, labels=None, dim=39):
        self.labels = list(labels or ALL)
        self.dim = dim
        self.label_idx = {p: i for i, p in enumerate(self.labels)}
        self.n_states = len(self.labels) * 3
        self.K = 1
        self.means = np.zeros((self.n_states, 1, dim), np.float32)
        self.vars = np.ones((self.n_states, 1, dim), np.float32)
        self.weights = np.ones((self.n_states, 1), np.float32)
        self.var_floor = np.full(dim, 1e-4, np.float32)
        self.meta = {}

    def state_id(self, label: str, j: int) -> int:
        return self.label_idx[label] * 3 + j

    def state_label(self, sid: int) -> str:
        return self.labels[sid // 3]

    def state_part(self, sid: int) -> int:
        return sid % 3

    def state_ids(self, labels) -> np.ndarray:
        return np.array([self.state_id(p, j) for p in labels for j in range(3)], np.int32)

    def loglik(self, feats: np.ndarray) -> np.ndarray:
        
        if len(feats) == 0:
            return np.zeros((0, self.n_states), np.float32)
        x = feats[:, None, None, :]
        diff = x - self.means[None, :, :, :]
        quad = np.einsum('tskd,skd->tsk', diff * diff, 1.0 / self.vars)
        const = -0.5 * np.sum(np.log(2 * np.pi * self.vars), axis=2)
        mix = const[None, :, :] - 0.5 * quad + np.log(np.maximum(self.weights, 1e-9))[None, :, :]
        mx = mix.max(axis=2, keepdims=True)
        return (mx[:, :, 0] + np.log(np.exp(mix - mx).sum(axis=2) + 1e-300)).astype(np.float32)

    def loglik_matrix(self, feats: np.ndarray, state_ids: np.ndarray) -> np.ndarray:
        return self.loglik(feats)[:, state_ids]

    def _initial_frames(self, recs):
        
        state_frames = [[] for _ in range(self.n_states)]
        for r in recs:
            feats, bounds = r['feats'], r['bounds']
            T = len(feats)
            for label, start, end in bounds:
                if label not in self.label_idx:
                    continue
                base = self.label_idx[label] * 3
                t0 = max(0, int(round(start * FS / HOP)))
                t1 = min(T, int(round(end * FS / HOP)))
                if t1 <= t0:
                    continue
                edges = np.linspace(t0, t1, 4)
                for j in range(3):
                    a, b = int(round(edges[j])), int(round(edges[j + 1]))
                    if b <= a:
                        b = min(t1, a + 1)
                    if b > a:
                        state_frames[base + j].append(feats[a:b])
        return state_frames

    def _class_pools(self, state_frames):
        pools = {}
        for s, fr in enumerate(state_frames):
            label = self.state_label(s)
            cls = MANNER.get(label, 'other')
            arrays = [a for a in (fr if isinstance(fr, list) else [fr]) if len(a)]
            if arrays:
                pools.setdefault(cls, []).extend(arrays)
        return {cls: (np.vstack(arrays).astype(np.float32) if arrays
                      else np.zeros((0, self.dim), np.float32))
                for cls, arrays in pools.items()}

    def _augment(self, s, frames, pools, rng, need=30):
        if len(frames) >= need:
            return frames
        label = self.state_label(s)
        pool = pools.get(MANNER.get(label, 'other'), np.zeros((0, self.dim), np.float32))
        if len(pool) == 0:
            return frames
        take = min(len(pool), 240)
        add = pool[rng.choice(len(pool), size=take, replace=len(pool) < take)]
        return np.vstack([frames, add]) if len(frames) else add

    def _fit_single(self, frames, s, global_mean, global_var):
        if len(frames) == 0:
            mu = global_mean.copy()
            var = global_var.copy()
        else:
            mu = frames.mean(axis=0)
            var = frames.var(axis=0) + self.var_floor
        self.means[s] = mu[None, :]
        self.vars[s] = var[None, :]
        self.weights[s] = [1.0]

    def _fit_mixture(self, frames, s):
        
        if len(frames) == 0:
            return
        means = self.means[s].copy()
        var = self.vars[s].mean(axis=0) + self.var_floor
        for _ in range(5):
            d = ((frames[:, None, :] - means[None, :, :]) ** 2 / var[None, None, :]).sum(axis=2)
            a = d.argmin(axis=1)
            for k in range(self.K):
                fk = frames[a == k]
                if len(fk):
                    means[k] = fk.mean(axis=0)
        a = ((frames[:, None, :] - means[None, :, :]) ** 2 / var[None, None, :]).sum(axis=2).argmin(axis=1)
        for k in range(self.K):
            fk = frames[a == k]
            if len(fk) > 1:
                self.means[s, k] = fk.mean(axis=0)
                self.vars[s, k] = fk.var(axis=0) + self.var_floor
                self.weights[s, k] = len(fk) / len(frames)
            else:
                self.weights[s, k] = 1e-3
        self.weights[s] = np.maximum(self.weights[s], 1e-3)
        self.weights[s] /= self.weights[s].sum()
        self.vars[s] = np.maximum(self.vars[s], self.var_floor[None, :])

    def _split_mixtures(self):
        
        if self.K == 2:
            return
        mu = self.means[:, 0].copy()
        sd = np.sqrt(self.vars[:, 0])
        self.means = np.stack([mu - 0.2 * sd, mu + 0.2 * sd], axis=1).astype(np.float32)
        self.vars = np.stack([self.vars[:, 0], self.vars[:, 0]], axis=1).astype(np.float32)
        self.weights = np.full((self.n_states, 2), 0.5, np.float32)
        self.K = 2

    def viterbi_states(self, feats: np.ndarray, labels) -> np.ndarray:
        
        ids = self.state_ids(labels)
        emit = self.loglik_matrix(feats, ids)
        T, L = emit.shape
        if T == 0:
            return np.zeros(0, np.int32)
        delta = emit[0].copy()
        back = np.zeros((T, L), np.int8)
        for t in range(1, T):
            prev = np.full(L, -np.inf, np.float32)
            prev[1:] = delta[:-1]
            take = prev > delta
            delta = emit[t] + LOG2 + np.where(take, prev, delta)
            back[t] = take
        path = np.zeros(T, np.int32)
        s = L - 1
        for t in range(T - 1, -1, -1):
            path[t] = s
            if t and back[t, s]:
                s -= 1
        return ids[path]

    def train(self, voice_dir: str, iterations: int = 3, log=None):
        
        say = log or (lambda _s: None)
        meta = json.load(open(os.path.join(voice_dir, 'voice.json'), encoding='utf-8'))
        recs = []
        total_sec = 0.0
        for r in meta['alignment']:
            x = load_recording(os.path.join(voice_dir, 'recordings', r['file']))
            feats = features(x, 1.0)
            labels = [p[0] for p in r['phones']]
            bounds = [(p[0], p[1], p[2]) for p in r['phones']]
            recs.append({'feats': feats, 'labels': labels, 'bounds': bounds})
            total_sec += len(x) / FS
        say(f'записей: {len(recs)}, речи: {total_sec:.0f} с, кадров: {sum(len(r["feats"]) for r in recs)}')

        state_frames = self._initial_frames(recs)
        pools = self._class_pools(state_frames)
        all_feats = np.vstack([r['feats'] for r in recs]) if recs else np.zeros((1, self.dim), np.float32)
        global_mean = all_feats.mean(axis=0)
        global_var = all_feats.var(axis=0) + 1e-3
        self.var_floor = _floor_var(all_feats)
        rng = np.random.default_rng(0)
        for s in range(self.n_states):
            fr = np.vstack(state_frames[s]) if state_frames[s] else np.zeros((0, self.dim), np.float32)
            fr = self._augment(s, fr, pools, rng)
            self._fit_single(fr, s, global_mean, global_var)
        say('начальные модели: по разметке ЛР 8')

        for it in range(iterations):
            frames = [[] for _ in range(self.n_states)]
            for r in recs:
                path = self.viterbi_states(r['feats'], r['labels'])
                for sid in range(self.n_states):
                    idx = np.where(path == sid)[0]
                    if len(idx):
                        frames[sid].append(r['feats'][idx])
            pools = self._class_pools(frames)
            if it == 1:
                self._split_mixtures()
                say('со второй итерации: смесь из 2 гауссиан')
            for s in range(self.n_states):
                fr = np.vstack(frames[s]) if frames[s] else np.zeros((0, self.dim), np.float32)
                fr = self._augment(s, fr, pools, rng)
                if self.K == 1:
                    self._fit_single(fr, s, global_mean, global_var)
                else:
                    self._fit_mixture(fr, s)
            say(f'итерация {it + 1}/{iterations}: модели пересчитаны')
        self.meta = {'voice': os.path.basename(voice_dir), 'recordings': len(recs),
                     'seconds': round(total_sec, 1), 'iterations': iterations, 'K': self.K}
        return self

    def save(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        np.savez_compressed(path, labels=np.array(self.labels), means=self.means,
                            vars=self.vars, weights=self.weights, dim=self.dim)
        if self.meta:
            with open(path + '.json', 'w', encoding='utf-8') as f:
                json.dump(self.meta, f, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path: str) -> 'AcousticModel':
        z = np.load(path, allow_pickle=False)
        m = cls([str(x) for x in z['labels']], int(z['dim']))
        m.means = z['means'].astype(np.float32)
        m.vars = z['vars'].astype(np.float32)
        m.weights = z['weights'].astype(np.float32)
        m.K = m.means.shape[1]
        m.var_floor = np.maximum(m.vars.reshape(-1, m.dim).var(axis=0) * 1e-3, 1e-4)
        j = path + '.json'
        if os.path.exists(j):
            try:
                m.meta = json.load(open(j, encoding='utf-8'))
            except ValueError:
                pass
        return m

    def copy(self) -> 'AcousticModel':
        m = AcousticModel(self.labels, self.dim)
        m.K = self.K
        m.means = self.means.copy()
        m.vars = self.vars.copy()
        m.weights = self.weights.copy()
        m.var_floor = self.var_floor.copy()
        m.meta = dict(self.meta)
        return m
