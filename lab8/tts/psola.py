from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, sosfiltfilt

from .features import FS, HOP, yin_f0


def pitch_marks(x: np.ndarray, hint: np.ndarray | None = None):
    f0, voiced = yin_f0(x)
    if hint is not None:
        f0, voiced = force_voicing(f0, voiced, hint)
    sos = butter(4, 900, 'low', fs=FS, output='sos')
    lp = sosfiltfilt(sos, x)
    marks, vflag, period = [], [], []
    n = len(x)
    k = 0
    nfr = len(f0)
    while k < nfr:
        if not voiced[k]:
            pos = k * HOP
            if pos < n:
                marks.append(pos)
                vflag.append(False)
                period.append(HOP)
            k += 1
            continue
        j = k
        while j < nfr and voiced[j]:
            j += 1
        s, e = k * HOP, min(j * HOP, n - 1)
        T = FS / max(f0[k], 50)
        first = s + int(np.argmax(lp[s: s + int(1.2 * T) + 1]))
        m = first
        while m < e:
            fi = min(m // HOP, nfr - 1)
            T = FS / max(f0[fi] if f0[fi] > 0 else FS / T, 50)
            marks.append(m)
            vflag.append(True)
            period.append(T)
            lo, hi = m + int(0.75 * T), m + int(1.25 * T) + 1
            if lo >= e:
                break
            m = lo + int(np.argmax(lp[lo: min(hi, n)]))
        k = j
    marks = np.array(marks, dtype=np.int64)
    order = np.argsort(marks)
    return marks[order], np.array(vflag)[order], np.array(period, float)[order], f0, voiced


def force_voicing(f0: np.ndarray, voiced: np.ndarray, hint: np.ndarray):
    h = np.zeros(len(f0), bool)
    m = min(len(hint), len(f0))
    h[:m] = hint[:m]
    good = voiced & (f0 > 0)
    need = h & ~good
    if not need.any():
        return f0, voiced
    f0 = f0.astype(float).copy()
    idx = np.arange(len(f0))
    if good.any():
        f0[need] = np.interp(idx[need], idx[good], f0[good])
    else:
        f0[need] = 120.0
    return f0, voiced | h


_HANN = {}


def _hann(n):
    if n not in _HANN:
        _HANN[n] = np.hanning(n)
    return _HANN[n]


@dataclass
class Half:
    label: str
    src0: int
    src1: int
    dur: float
    gain: float = 1.0
    raw: np.ndarray | None = None


def local_periods(marks: np.ndarray, voiced: np.ndarray, period: np.ndarray) -> np.ndarray:
    P = period.astype(float).copy()
    d = np.diff(marks).astype(float)
    left = np.r_[np.inf, d]
    right = np.r_[d, np.inf]
    near = np.minimum(left, right)
    ok = voiced & np.isfinite(near) & (near > FS / 450) & (near < FS / 55)
    P[ok] = near[ok]
    return P


XFADE = 0.025
TAPS = ('r', "r'")
TAP_MAX_SHIFT = 1.12


def _grain(audio, c, P, alpha):
    L = max(int(P / alpha), 8)
    if c - L * alpha - 2 < 0 or c + L * alpha + 2 >= len(audio):
        return None, L
    if alpha == 1.0:
        return audio[c - L: c + L + 1], L
    lo_i = int(c - L * alpha) - 1
    local = audio[lo_i: int(c + L * alpha) + 3]
    return np.interp(c + np.arange(-L, L + 1) * alpha - lo_i, np.arange(len(local)), local), L


def _nearest(mk, s):
    i = int(np.clip(np.searchsorted(mk, s), 0, len(mk) - 1))
    if i > 0 and abs(mk[i - 1] - s) < abs(mk[i] - s):
        i -= 1
    return i


def overlap_add(halves: list[Half], audio: np.ndarray, marks: np.ndarray, voiced: np.ndarray,
                period: np.ndarray, f0_at, alpha: float = 1.0) -> np.ndarray:
    total = int(sum(h.dur for h in halves)) + 4 * FS // 100
    out = np.zeros(total)
    wsum = np.zeros(total)
    P_all = local_periods(marks, voiced, period)
    nx = int(XFADE * FS)
    t0 = 0.0
    t = 0.0
    g_prev = None
    prev = None
    for h in halves:
        n_out = int(round(h.dur))
        t_end = t0 + h.dur
        if h.label == '_' or n_out <= 0 or h.raw is not None:
            if h.raw is not None and n_out > 0:
                seg = h.raw[:n_out] * h.gain
                out[int(t0): int(t0) + len(seg)] += seg
                wsum[int(t0): int(t0) + len(seg)] += 1
            else:
                g_prev = None
            t0, t = t_end, max(t, t_end)
            prev = None
            continue
        lo, hi = np.searchsorted(marks, [h.src0, h.src1])
        if hi <= lo:
            lo, hi = max(0, lo - 1), min(len(marks), lo + 1)
        mk, vf, pr = marks[lo:hi], voiced[lo:hi], P_all[lo:hi]
        src_len = max(h.src1 - h.src0, 1)
        jump = prev is not None and abs(h.src0 - prev[0]) > 5
        t = max(t, t0)
        while t < t_end:
            s = h.src0 + min(max((t - t0) / n_out, 0.0), 1.0) * src_len
            i = _nearest(mk, s)
            c, P = int(mk[i]), int(pr[i])
            if not vf[i]:
                step = HOP
            elif f0_at is None:
                step = float(max(pr[i], FS / 450))
            else:
                f = max(float(f0_at(t)), 40.0)
                if h.label in TAPS:
                    src_f = FS / max(pr[i], 1.0)
                    f = float(np.clip(f, src_f / TAP_MAX_SHIFT, src_f * TAP_MAX_SHIFT))
                step = FS / f
            raw, L = _grain(audio, c, P, alpha)
            if raw is None:
                t += step
                continue
            w = 1.0
            if jump and vf[i] and t - t0 < nx:
                s_old = prev[0] + (t - t0) * prev[1]
                j = _nearest(marks, s_old)
                if voiced[j] and abs(marks[j] - s_old) < P_all[j]:
                    old, L2 = _grain(audio, int(marks[j]), P, alpha)
                    if old is not None and L2 == L:
                        w = 0.5 - 0.5 * np.cos(np.pi * (t - t0) / nx)
                        e_new, e_old = np.sqrt(np.mean(raw ** 2)) + 1e-9, np.sqrt(np.mean(old ** 2)) + 1e-9
                        raw = w * raw + (1 - w) * old * (e_new / e_old)
            g = h.gain
            if g_prev is not None:
                g = g_prev + (h.gain - g_prev) * min(1.0, (t - t0) / max(0.4 * n_out, 1.0))
            win = _hann(2 * L + 1)
            grain = raw * win * g
            pos = int(round(t)) - L
            a, b = max(pos, 0), min(pos + 2 * L + 1, total)
            if b > a:
                out[a:b] += grain[a - pos: b - pos]
                wsum[a:b] += win[a - pos: b - pos]
            t += step
        t0 = t_end
        g_prev = h.gain
        prev = (h.src1, src_len / max(n_out, 1))
    norm = np.where(wsum > 0.5, wsum, np.maximum(wsum, 0.5))
    y = out / norm * np.minimum(wsum / 0.5, 1)
    return y[: int(t0)]
