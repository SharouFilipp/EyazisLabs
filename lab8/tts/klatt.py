from dataclasses import dataclass

import numpy as np
from scipy.signal import lfilter

from .phones import MANNER, is_vowel, hard, is_soft

FS = 22050
FRAME = 0.005
HOP = int(FS * FRAME)

VOWEL_F = {'a': (700, 1250, 2550), 'o': (520, 900, 2450), 'u': (320, 750, 2300), 'i': (280, 2250, 3000),
           'y': (300, 1550, 2400), 'e': (470, 1900, 2550), '@': (500, 1350, 2450)}
VOWEL_B = {'a': (90, 100, 150), 'o': (80, 90, 150), 'u': (60, 80, 150), 'i': (55, 100, 200),
           'y': (60, 100, 160), 'e': (70, 100, 180), '@': (80, 100, 160)}

PLACE = {'p': 'lab', 'b': 'lab', 'm': 'lab', 'f': 'lab', 'v': 'lab',
         't': 'den', 'd': 'den', 'n': 'den', 's': 'den', 'z': 'den', 'l': 'den', 'r': 'den', 'ts': 'den',
         'k': 'vel', 'g': 'vel', 'x': 'vel', 'sh': 'pal', 'zh': 'pal', 'ch': 'alv', 'sch': 'alv', 'j': 'alv'}
LOCUS = {('lab', False): (250, 850, 2200), ('lab', True): (250, 1800, 2600),
         ('den', False): (250, 1600, 2600), ('den', True): (250, 2050, 2900),
         ('vel', False): (250, 1500, 2250), ('vel', True): (250, 2200, 2800),
         ('pal', False): (250, 1550, 2250), ('pal', True): (250, 1550, 2250),
         ('alv', False): (250, 2100, 2800), ('alv', True): (250, 2100, 2800)}
SONORANT_F = {'m': (250, 1100, 2300), "m'": (250, 1700, 2500), 'n': (250, 1500, 2600), "n'": (250, 2000, 2800),
              'l': (350, 950, 2500), "l'": (300, 1700, 2700), 'r': (450, 1300, 2400), "r'": (350, 1800, 2700),
              'j': (280, 2200, 2950), 'v': (260, 1100, 2300), "v'": (260, 1700, 2500)}
NASAL_ZERO = {'m': 1000, "m'": 1300, 'n': 1600, "n'": 1900}
FRIC = {'s': [(5500, 1500, 1.0), (8000, 2000, 0.6)], "s'": [(6300, 1500, 1.0), (8500, 2000, 0.6)],
        'sh': [(2300, 600, 0.8), (3800, 1200, 0.9)], 'sch': [(3200, 900, 1.0), (5000, 1500, 0.7)],
        'f': 'flat', "f'": 'flat', 'x': [(1400, 500, 0.8), (2700, 900, 0.5)], "x'": [(2900, 800, 0.9), (4500, 1500, 0.4)]}
FRIC['z'], FRIC["z'"], FRIC['zh'], FRIC['v'], FRIC["v'"] = FRIC['s'], FRIC["s'"], FRIC['sh'], 'flat', 'flat'
BURST = {'p': [(1000, 1800, 0.5)], 't': [(4200, 2000, 1.0)], 'k': [(1900, 800, 0.9)],
         "p'": [(1500, 2000, 0.5)], "t'": [(5000, 2000, 1.0)], "k'": [(2900, 900, 0.9)]}
ASP_MS = {'p': 20, 't': 22, 'k': 35}


@dataclass
class KlattVoice:
    name: str = 'Робот (мужской)'
    f0_base: float = 110.0
    formant_scale: float = 1.0
    oq: float = 0.6
    tilt: float = 0.65
    breath: float = 0.01
    whisper: bool = False
    vowel_override: dict | None = None


def _coefs(f, bw):
    f = np.minimum(f, FS / 2 - 200)
    c = -np.exp(-2 * np.pi * bw / FS)
    b = 2 * np.exp(-np.pi * bw / FS) * np.cos(2 * np.pi * f / FS)
    a = 1 - b - c
    return a, b, c


def _res_blocks(x, f, bw, anti=False):
    A, B, C = _coefs(np.asarray(f, float), np.asarray(bw, float))
    y = np.empty_like(x)
    zi = np.zeros(2)
    for k in range(len(A)):
        s = slice(k * HOP, (k + 1) * HOP)
        seg = x[s]
        if not len(seg):
            break
        if anti:
            bb = np.array([1, -B[k], -C[k]]) / A[k]
            y[s], zi = lfilter(bb, [1.0], seg, zi=zi)
        else:
            y[s], zi = lfilter([A[k]], [1.0, -B[k], -C[k]], seg, zi=zi)
    return y


class Track:

    def __init__(self):
        self.t, self.v = [], []

    def add(self, t, v):
        self.t.append(t)
        self.v.append(v)

    def render(self, n_frames, default):
        if not self.t:
            return np.full(n_frames, default, float)
        order = np.argsort(self.t, kind='stable')
        tt = np.array(self.t)[order]
        vv = np.array(self.v, float)[order]
        return np.interp(np.arange(n_frames) * FRAME * 1000, tt, vv)


def _consonant_locus(lab, vowel_neighbor=None):
    soft = is_soft(lab) or lab in ('ch', 'sch', 'j')
    place = PLACE.get(hard(lab), 'den')
    return LOCUS[(place, soft)]


def synthesize(utt, voice: KlattVoice | None = None, seed: int = 1, stages: dict | None = None) -> np.ndarray:
    v = voice or KlattVoice()
    rng = np.random.default_rng(seed)
    bounds = utt.boundaries()
    total_ms = bounds[-1]
    n_frames = int(np.ceil(total_ms / 1000 / FRAME)) + 1
    n = n_frames * HOP
    F = [Track() for _ in range(3)]
    Bw = [Track() for _ in range(3)]
    av, af, ah, ab = (np.zeros(n_frames) for _ in range(4))
    fric_spec = [None] * n_frames
    nasal_z = np.zeros(n_frames)
    fs_ = v.formant_scale
    vowel_f = dict(VOWEL_F)
    if v.vowel_override:
        vowel_f.update(v.vowel_override)

    def frames(t0, t1):
        a, b = int(round(t0 / 1000 / FRAME)), int(round(t1 / 1000 / FRAME))
        return slice(max(a, 0), min(max(b, a + 1), n_frames))

    def ramp(arr, t0, t1, val, edge=8.0):
        sl = frames(t0, t1)
        k = np.arange(sl.start, sl.stop) * FRAME * 1000
        e = np.minimum(1, np.minimum(k - t0, t1 - k) / edge + 0.5)
        arr[sl] = np.maximum(arr[sl], val * np.clip(e, 0, 1))

    phones = utt.phones
    for i, p in enumerate(phones):
        t0, t1 = bounds[i], bounds[i + 1]
        d = t1 - t0
        lab = p.label
        man = MANNER.get(lab, 'pause')
        if lab == '_':
            continue
        if is_vowel(lab):
            f = np.array(vowel_f[lab], float)
            if not p.stressed and lab != '@':
                f = 0.75 * f + 0.25 * np.array(vowel_f['@'])
            bw = VOWEL_B[lab]
            for k in range(3):
                F[k].add(t0 + 0.35 * d, f[k] * fs_)
                F[k].add(t1 - 0.35 * d, f[k] * fs_)
                Bw[k].add(t0 + 0.5 * d, bw[k])
            ramp(av, t0, t1, 1.0 if p.stressed else 0.85)
            continue
        if lab in SONORANT_F:
            f = SONORANT_F[lab]
            for k in range(3):
                F[k].add(t0 + 0.3 * d, f[k] * fs_)
                F[k].add(t1 - 0.3 * d, f[k] * fs_)
                Bw[k].add(t0 + 0.5 * d, (100, 120, 200)[k])
            amp = {'nasal': 0.45, 'liquid': 0.55, 'trill': 0.55, 'glide': 0.6}.get(man, 0.35)
            if hard(lab) == 'v':
                amp = 0.35
                ramp(af, t0, t1, 0.05)
                for fr in range(frames(t0, t1).start, frames(t0, t1).stop):
                    fric_spec[fr] = 'flat'
            ramp(av, t0, t1, amp)
            if man == 'nasal':
                sl = frames(t0, t1)
                nasal_z[sl] = NASAL_ZERO[lab]
            if man == 'trill':
                taps = 2 if d > 70 else 1
                for tp in range(taps):
                    c = t0 + d * (tp + 1) / (taps + 1)
                    sl = frames(c - 7, c + 7)
                    av[sl] *= 0.15
            continue
        loc = _consonant_locus(lab)
        for k in range(3):
            F[k].add(t0 + 0.5 * d, loc[k] * fs_)
        voiced = lab in ('b', "b'", 'd', "d'", 'g', "g'", 'z', "z'", 'zh')
        if man == 'stop':
            h = hard(lab)
            hv = {'b': 'p', 'd': 't', 'g': 'k'}.get(h, h)
            key = hv + ("'" if lab.endswith("'") else '')
            asp = 0 if voiced else ASP_MS.get(hv, 20)
            rel = t1 - asp - 8
            if voiced:
                ramp(av, t0, rel, 0.12, edge=4)
            sl = frames(rel, rel + 8)
            ab[sl] = 1.0
            for fr in range(sl.start, sl.stop):
                fric_spec[fr] = BURST[key]
            if lab.endswith("'"):
                sl2 = frames(rel + 5, t1)
                ramp(af, rel + 5, t1 + 5, 0.25, edge=4)
                for fr in range(sl2.start, sl2.stop):
                    fric_spec[fr] = FRIC["s'"] if hv == 't' else BURST[key]
            if asp:
                ramp(ah, rel + 4, t1 + 6, 0.35, edge=4)
            continue
        if man == 'affr':
            rel = t0 + 0.4 * d
            sl = frames(rel - 6, rel + 4)
            ab[sl] = 0.8
            spec = FRIC['s'] if lab == 'ts' else FRIC['sch']
            for fr in range(sl.start, frames(rel, t1).stop):
                fric_spec[fr] = spec
            ramp(af, rel, t1, 0.8, edge=5)
            continue
        if man == 'fric':
            spec = FRIC.get(lab, FRIC.get(hard(lab), 'flat'))
            sl = frames(t0, t1)
            for fr in range(sl.start, sl.stop):
                fric_spec[fr] = spec
            gain = 0.35 if spec == 'flat' else (0.55 if hard(lab) == 'x' else 0.85)
            if voiced:
                gain *= 0.6
                ramp(av, t0, t1, 0.3)
            ramp(af, t0, t1, gain, edge=12)
            continue

    f1 = F[0].render(n_frames, 500)
    f2 = F[1].render(n_frames, 1500)
    f3 = F[2].render(n_frames, 2500)
    b1 = Bw[0].render(n_frames, 80)
    b2 = Bw[1].render(n_frames, 100)
    b3 = Bw[2].render(n_frames, 160)
    if v.whisper:
        f1 = f1 + 120 * fs_
        b1, b2, b3 = b1 * 1.6, b2 * 1.5, b3 * 1.4

    t_ms = np.arange(n) / FS * 1000
    f0 = utt.f0_at(t_ms)
    knots = np.arange(0, t_ms[-1] + 100, 50)
    wobble = np.interp(t_ms, knots, rng.standard_normal(len(knots)))
    f0 = f0 * (1 + 0.006 * np.sin(2 * np.pi * 4.3 * t_ms / 1000) + 0.008 * wobble)
    phase = np.cumsum(f0 / FS) % 1.0
    x = phase / v.oq
    glott = np.where(phase < v.oq, 2 * x - 3 * x ** 2, 0.0)
    glott -= glott.mean()
    glott = lfilter([1 - v.tilt], [1, -v.tilt], glott)
    glott /= np.max(np.abs(glott)) + 1e-9
    noise = rng.standard_normal(n)
    open_mask = (phase < v.oq).astype(float)
    av_s = np.repeat(av, HOP)[:n]
    ah_s = np.repeat(ah, HOP)[:n]
    af_s = np.repeat(af, HOP)[:n]
    ab_s = np.repeat(ab, HOP)[:n]
    if v.whisper:
        lar = noise * (0.25 * av_s + 0.2 * ah_s)
    else:
        lar = glott * av_s + noise * (v.breath * av_s * (0.4 + open_mask) + 0.12 * ah_s)
    if stages is not None:
        stages['1_источник_голос'] = glott * av_s
        stages['2_источник_шум_придыхания'] = lar - (0 if v.whisper else glott * av_s)
        stages['3_источник_всё'] = lar.copy()

    y = lar
    if np.any(nasal_z > 0):
        z = np.where(nasal_z > 0, nasal_z, 3000.0)
        zb = np.where(nasal_z > 0, 120.0, 3000.0)
        y_n = _res_blocks(y, z, zb, anti=True)
        mask = np.repeat(nasal_z > 0, HOP)[:n]
        y = np.where(mask, y_n, y)
    y = _res_blocks(y, f1, b1)
    y = _res_blocks(y, f2, b2)
    y = _res_blocks(y, f3, b3)
    y = _res_blocks(y, np.full(n_frames, 3500 * fs_), np.full(n_frames, 250.0))
    y = _res_blocks(y, np.full(n_frames, 4300 * fs_), np.full(n_frames, 300.0))

    if stages is not None:
        stages['4_после_каскада_формант'] = y.copy()

    fr_out = np.zeros(n)
    fnoise = noise * np.where(av_s > 0.2, 0.5 + 0.8 * open_mask, 1.0)
    specs = {}
    for k, s in enumerate(fric_spec):
        if s is not None:
            specs.setdefault(id(s) if s != 'flat' else 'flat', (s, []))[1].append(k)
    gain_s = af_s + ab_s * 1.6
    for key, (spec, frs) in specs.items():
        mask = np.zeros(n_frames, bool)
        mask[frs] = True
        m = np.repeat(mask, HOP)[:n]
        src = fnoise * gain_s * m
        if spec == 'flat':
            fr_out += 0.5 * lfilter([1, -0.6], [1], src)
            continue
        for (fc, bw, g) in spec:
            a_, b_, c_ = _coefs(np.array([fc]), np.array([bw]))
            fr_out += g * lfilter([1 - b_[0] - c_[0]], [1, -b_[0], -c_[0]], src) * (bw / 400)
    if stages is not None:
        stages['5_параллельная_ветвь_шумы_согласных'] = fr_out.copy()
    out = 0.6 * y / (np.max(np.abs(y)) + 1e-9) + 0.25 * fr_out / (np.percentile(np.abs(fr_out), 99.9) + 1e-9) if np.any(fr_out) \
        else 0.6 * y / (np.max(np.abs(y)) + 1e-9)
    out = lfilter([1, -1], [1, -0.995], out)
    out = out[: int(total_ms / 1000 * FS)]
    if stages is not None:
        stages['6_смесь_ветвей'] = out.copy()
    if v.whisper:
        ref = np.percentile(np.abs(out), 99.7) + 1e-9
        return np.clip(out / ref * 0.8, -0.95, 0.95).astype(np.float32)
    return (out / (np.max(np.abs(out)) + 1e-9) * 0.9).astype(np.float32)
