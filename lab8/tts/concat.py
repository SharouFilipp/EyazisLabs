import json
import os

import numpy as np

from . import klatt
from .features import FS
from .phones import MANNER, PAIRED, VOICED_TO_VOICELESS, VOICELESS_TO_VOICED, is_vowel, hard
from .psola import Half, overlap_add

VOWEL_SUBST = {'a': {'@': 0.4, 'o': 0.6, 'e': 0.9}, 'o': {'a': 0.5, 'u': 0.8, '@': 0.7},
               'e': {'i': 0.5, 'a': 0.9, 'y': 0.8}, 'i': {'y': 0.4, 'e': 0.5}, 'y': {'i': 0.4, '@': 0.6},
               'u': {'o': 0.7, '@': 0.9}, '@': {'a': 0.4, 'y': 0.6, 'i': 0.7}}


def similar(p: str) -> dict:
    out = {p: 0.0}
    if is_vowel(p):
        out.update(VOWEL_SUBST.get(p, {}))
        return out
    if p == '_':
        return out
    h = hard(p)
    if h in PAIRED:
        out[h if p.endswith("'") else h + "'"] = 0.5
    for q in (VOICED_TO_VOICELESS.get(p), VOICELESS_TO_VOICED.get(p)):
        if q:
            out.setdefault(q, 0.8)
    extra = {'sch': {'sh': 0.6, 'ch': 0.9}, 'ch': {"t'": 0.8, 'sch': 0.9}, 'ts': {'t': 0.8, 's': 0.9},
             'j': {'i': 0.6}, 'zh': {'sh': 0.8}, 'sh': {'sch': 0.6}}
    for q, c in extra.get(p, {}).items():
        out.setdefault(q, c)
    return out


class Voice:

    def __init__(self, voice_dir: str):
        self.dir = voice_dir
        self.meta = json.load(open(os.path.join(voice_dir, 'voice.json'), encoding='utf-8'))
        z = np.load(os.path.join(voice_dir, 'voice.npz'))
        a = z['audio']
        self.audio = a.astype(np.float32) / 32767 if a.dtype == np.int16 else a
        self.marks, self.mvoiced, self.mperiod = z['marks'], z['mvoiced'], z['mperiod']
        self.mfcc0, self.mfcc1 = z['mfcc0'], z['mfcc1']
        units = json.load(open(os.path.join(voice_dir, 'units.json'), encoding='utf-8'))
        self.units = units
        self.by_diph: dict[tuple, list[int]] = {}
        self.by_left: dict[str, list[int]] = {}
        self.by_right: dict[str, list[int]] = {}
        for i, u in enumerate(units):
            self.by_diph.setdefault((u[0], u[1]), []).append(i)
            self.by_left.setdefault(u[0], []).append(i)
            self.by_right.setdefault(u[1], []).append(i)
        self.U = np.array([[u[10], u[11], u[12], u[13], u[2], u[4]] for u in units], float)
        self.phone_rms = self.meta['phone_rms']
        self.name = self.meta['name']
        self.klatt_voice = klatt.KlattVoice(name='робот под диктора', f0_base=self.meta['f0_median'],
                                            formant_scale=self.meta['formant_scale'],
                                            vowel_override={k: tuple(v) for k, v in self.meta['vowel_formants'].items()})

    def target_cost(self, i, tgt) -> float:
        u = self.units[i]
        c = 0.0
        if is_vowel(u[0]) and u[5] != tgt['sa']:
            c += 0.6
        if is_vowel(u[1]) and u[6] != tgt['sb']:
            c += 0.6
        if u[7] != tgt['prev']:
            c += 0.12 if MANNER.get(u[7]) == MANNER.get(tgt['prev']) else 0.25
        if u[8] != tgt['next']:
            c += 0.12 if MANNER.get(u[8]) == MANNER.get(tgt['next']) else 0.25
        f0u = u[11] or u[10]
        if f0u and tgt['f0']:
            c += 0.5 * abs(np.log(f0u / tgt['f0']))
        if tgt.get('da') and u[0] != '_':
            c += 0.3 * abs(np.log(max(u[3] - u[2], 1) / tgt['da']))
        if tgt.get('db') and u[1] != '_':
            c += 0.3 * abs(np.log(max(u[4] - u[3], 1) / tgt['db']))
        return c

    def join_cost(self, i, j) -> float:
        if i is None or j is None:
            return 0.5
        ui, uj = self.units[i], self.units[j]
        if ui[4] == uj[2]:
            return 0.0
        d = float(np.linalg.norm(self.mfcc1[i] - self.mfcc0[j])) / 12
        fa, fb = ui[11], uj[10]
        if fa and fb:
            d += 2.0 * abs(np.log(fa / fb))
        d += 0.3 * abs(np.log((ui[13] + 1e-4) / (uj[12] + 1e-4)))
        return d

    def join_matrix(self, R, L):
        P, C = len(R), len(L)
        out = np.full((P, C), 0.5)
        ri = np.array([r if r is not None else -1 for r in R])
        li = np.array([c if c is not None else -1 for c in L])
        okr, okl = ri >= 0, li >= 0
        if not okr.any() or not okl.any():
            return out
        U = self.U
        r, l_ = ri[okr], li[okl]
        d = np.linalg.norm(self.mfcc1[r][:, None, :] - self.mfcc0[l_][None, :, :], axis=2) / 12
        fa, fb = U[r, 1][:, None], U[l_, 0][None, :]
        both = (fa > 0) & (fb > 0)
        d += np.where(both, 2.0 * np.abs(np.log(np.where(both, fa, 1) / np.where(both, fb, 1))), 0)
        d += 0.3 * np.abs(np.log((U[r, 3][:, None] + 1e-4) / (U[l_, 2][None, :] + 1e-4)))
        contiguous = U[r, 5][:, None] == U[l_, 4][None, :]
        d = np.where(contiguous, 0.0, d)
        out[np.ix_(okr, okl)] = d
        return out

    def candidates(self, tgt, k=25):
        a, b = tgt['a'], tgt['b']
        found = [(i, 0.0) for i in self.by_diph.get((a, b), [])]
        if not found:
            for a2, ca in similar(a).items():
                for b2, cb in similar(b).items():
                    if ca + cb == 0:
                        continue
                    found += [(i, ca + cb) for i in self.by_diph.get((a2, b2), [])]
        if not found and a in self.by_left and b in self.by_right:
            L = self.by_left[a][:6]
            R = self.by_right[b][:6]
            found = [((li, ri), 1.5) for li in L for ri in R]
        if not found:
            return [(None, 3.0)]
        scored = []
        for i, sub in found:
            if isinstance(i, tuple):
                tc = sub + 0.5 * (self.target_cost(i[0], tgt) + self.target_cost(i[1], tgt))
            else:
                tc = sub + self.target_cost(i, tgt)
            scored.append((tc, i))
        scored.sort(key=lambda x: x[0])
        return [(i, tc) for tc, i in scored[:k]]

    def select(self, targets):
        cands = [self.candidates(t) for t in targets]
        right = lambda c: c[1] if isinstance(c, tuple) else c
        left = lambda c: c[0] if isinstance(c, tuple) else c
        cost = [np.array([tc for _, tc in cands[0]])]
        back = [None]
        for k in range(1, len(targets)):
            prev, cur = cands[k - 1], cands[k]
            tc = np.array([c for _, c in cur])
            jc = self.join_matrix([right(p[0]) for p in prev], [left(c[0]) for c in cur])
            tot = cost[-1][:, None] + jc + tc[None, :]
            back.append(np.argmin(tot, axis=0))
            cost.append(np.min(tot, axis=0))
        path = [int(np.argmin(cost[-1]))]
        for k in range(len(targets) - 1, 0, -1):
            path.append(int(back[k][path[-1]]))
        path.reverse()
        return [cands[k][path[k]][0] for k in range(len(targets))], float(np.min(cost[-1]))

    def synthesize(self, utt, alpha: float = 1.0, return_info=False, stages: dict | None = None):
        phs = utt.phones
        bounds = utt.boundaries()
        targets = []
        for k in range(len(phs) - 1):
            a, b = phs[k], phs[k + 1]
            targets.append({'a': a.label, 'b': b.label, 'sa': int(a.stressed), 'sb': int(b.stressed),
                            'prev': phs[k - 1].label if k else '_',
                            'next': phs[k + 2].label if k + 2 < len(phs) else '_',
                            'f0': float(utt.f0_at(bounds[k + 1])) if b.label != '_' else 0.0,
                            'da': a.dur / 2 / 1000 * FS, 'db': b.dur / 2 / 1000 * FS})
        chosen, total = self.select(targets)
        halves = [Half('_', 0, 0, phs[0].dur / 2 / 1000 * FS)]
        robot = None
        info = []
        for k, u in enumerate(chosen):
            a, b = phs[k], phs[k + 1]
            da, db = a.dur / 2 / 1000 * FS, b.dur / 2 / 1000 * FS
            if u is None:
                if robot is None:
                    robot = klatt.synthesize(utt, self.klatt_voice)
                    robot = robot * 0.25
                s = int(bounds[k] / 1000 * FS + da)
                halves.append(Half(a.label, 0, 0, da, raw=robot[s:s + int(da)]))
                halves.append(Half(b.label, 0, 0, db, raw=robot[s + int(da):s + int(da + db)]))
                info.append({'diphone': f'{a.label}-{b.label}', 'source': 'робот'})
                continue
            if isinstance(u, tuple):
                ul, ur = self.units[u[0]], self.units[u[1]]
                info.append({'diphone': f'{a.label}-{b.label}', 'source': 'склейка',
                             'utt': [ul[9], ur[9]]})
            else:
                ul = ur = self.units[u]
                info.append({'diphone': f'{a.label}-{b.label}', 'source': f'{ul[0]}-{ul[1]}', 'utt': ul[9]})
            ga = self._gain(a.label, ul[12])
            gb = self._gain(b.label, ur[13])
            halves.append(Half(a.label, ul[2], ul[3], da, ga))
            halves.append(Half(b.label, ur[3], ur[4], db, gb))
        halves.append(Half('_', 0, 0, phs[-1].dur / 2 / 1000 * FS))
        f0_fun = lambda t: utt.f0_at(t / FS * 1000)
        if stages is not None:
            parts = []
            for h in halves:
                if h.raw is not None:
                    parts.append(h.raw)
                elif h.label == '_':
                    parts.append(np.zeros(int(h.dur)))
                else:
                    parts.append(self.audio[h.src0:h.src1] * h.gain)
            stages['1_куски_записи_как_есть'] = np.concatenate(parts) if parts else np.zeros(1)
            pos = np.cumsum([0] + [len(q) for q in parts])
            spans = []
            for j in range(len(halves) // 2):
                lab = halves[2 * j].label
                if is_vowel(lab) and halves[2 * j + 1].label == lab:
                    a0, a1 = pos[2 * j], pos[2 * j + 2]
                    if a1 - a0 > 0.05 * FS:
                        spans.append((int(a0 + 0.25 * (a1 - a0)), int(a1 - 0.25 * (a1 - a0))))
            stages['_гласные_этапа_1'] = spans
            stages['2_psola_только_длительность'] = overlap_add(halves, self.audio, self.marks, self.mvoiced,
                                                                self.mperiod, None, alpha)
        y = overlap_add(halves, self.audio, self.marks, self.mvoiced, self.mperiod, f0_fun, alpha)
        if stages is not None:
            stages['3_psola_длительность_и_мелодика'] = y.copy()
        y = y / (np.max(np.abs(y)) + 1e-9) * 0.9
        if return_info:
            return y.astype(np.float32), {'cost': total, 'units': info}
        return y.astype(np.float32)

    def _gain(self, label, rms):
        if label == '_' or label not in self.phone_rms or rms <= 1e-5:
            return 1.0
        return float(np.clip(self.phone_rms[label] / rms, 0.5, 2.0))
